"""Google Drive storage for updater settings and downloaded mod archives."""
import base64
import ctypes
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile

from updater_catalog import settings_from_data
from updater_core import MAX_DOWNLOAD, UpdateError
from updater_i18n import tr

AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_TYPE = "application/vnd.google-apps.folder"
TAG = "rimworldUpdaterUserData"
MEMBER = "UserData/settings.json"
MAX_SETTINGS = 8 * 1024 * 1024
MAX_ARCHIVE = 5 * 1024 * 1024
UPLOAD_CHUNK = 8 * 1024 * 1024
MOD_BACKUP_FOLDER = "RimWorldGitHubUpdater Mod Backups"


@dataclass(frozen=True)
class Account:
    client_id: str
    client_secret: str
    refresh_token: str
    label: str
    auto_backup: bool = False
    auto_mod_backup: bool = False


@dataclass(frozen=True)
class Backup:
    file_id: str
    name: str
    created: str


def account_file():
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local or not Path(local).is_absolute():
        raise UpdateError(tr("Google Drive 백업을 사용하려면 Windows 사용자 환경이 필요합니다."))
    return Path(local) / "RimWorldGitHubUpdater" / "CloudBackup" / "account.bin"


def protect(data, *, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob)]
    function.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.cast(source, ctypes.c_void_p))
    output = Blob()
    if not function(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(output)):
        raise UpdateError(tr("Windows 사용자 계정의 Google 로그인 정보를 읽거나 보호할 수 없습니다."))
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staging = Path(temporary.name)
        try:
            temporary.write(data)
        except OSError:
            temporary.close()
            staging.unlink(missing_ok=True)
            raise
    try:
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def load_account():
    try:
        path = account_file()
        with path.open("rb") as source:
            raw = source.read(65537)
    except FileNotFoundError:
        return None
    if len(raw) > 65536:
        raise UpdateError(tr("저장된 Google 계정 정보 파일이 올바르지 않습니다."))
    try:
        saved = Account(**json.loads(protect(raw, decrypt=True)))
        if not isinstance(saved.refresh_token, str) or not saved.refresh_token:
            raise ValueError
        return saved
    except (TypeError, ValueError) as error:
        raise UpdateError(tr("저장된 Google 계정 정보를 읽을 수 없습니다. 계정을 다시 연결하세요.")) from error


def save_account(account):
    encoded = json.dumps(asdict(account), ensure_ascii=False).encode()
    write_atomic(account_file(), protect(encoded))


def forget_account():
    account_file().unlink(missing_ok=True)


def read_client(path):
    try:
        with path.open("rb") as source:
            data = source.read(65537)
        if len(data) > 65536:
            raise ValueError
        config = json.loads(data)["installed"]
        client, secret = config["client_id"], config.get("client_secret", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client) or not isinstance(secret, str):
            raise ValueError
    except (KeyError, TypeError, ValueError) as error:
        raise UpdateError(tr("Google Cloud에서 받은 데스크톱 앱 OAuth 클라이언트 JSON을 선택하세요.")) from error
    return client, secret


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def google_request(url, *, token="", payload=None, content_type="", limit=MAX_ARCHIVE):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"oauth2.googleapis.com", "www.googleapis.com"}:
        raise UpdateError(tr("Google 백업 요청 주소가 올바르지 않습니다."))
    headers = {"Accept": "*/*"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if content_type:
        headers["Content-Type"] = content_type
    try:
        request = urllib.request.Request(url, data=payload, headers=headers)
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        details = {
            400: tr("OAuth 설정을 확인하거나 Google 계정을 다시 연결하세요."),
            401: tr("Google 계정을 다시 연결하세요."),
            403: tr("Drive API 사용 설정, 계정 권한 또는 저장공간을 확인하세요."),
            429: tr("요청이 많습니다. 잠시 뒤 다시 시도하세요."),
        }
        raise UpdateError(tr('Google Drive 요청 실패 (HTTP {0}). {1}', error.code, details.get(error.code, '')).strip()) from None
    except OSError as error:
        raise UpdateError(tr("Google Drive에 연결하지 못했습니다. 인터넷 연결을 확인하세요.")) from error
    if len(data) > limit:
        raise UpdateError(tr("Google Drive에서 받은 데이터가 너무 큽니다."))
    return data


def google_json(url, **options):
    try:
        result = json.loads(google_request(url, **options))
    except ValueError as error:
        raise UpdateError(tr("Google 서버 응답을 읽을 수 없습니다.")) from error
    if not isinstance(result, dict):
        raise UpdateError(tr("Google 서버 응답을 읽을 수 없습니다."))
    return result


def oauth_token(client, secret, **params):
    values = {"client_id": client, **params}
    if secret:
        values["client_secret"] = secret
    return google_json(TOKEN, payload=urllib.parse.urlencode(values).encode(),
                       content_type="application/x-www-form-urlencoded", limit=65536)


def callback_code(client, progress):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            page = urllib.parse.urlsplit(self.path)
            fields = urllib.parse.parse_qs(page.query)
            received_states = fields.get("state", [])
            if (page.path != "/" or len(received_states) != 1
                    or not hmac.compare_digest(received_states[0].encode(), state.encode())):
                self.send_error(400)
                return
            code = fields.get("code", [""])[0]
            result["code"] = code if not fields.get("error") else ""
            text = tr("인증 응답을 받았습니다. 이 창을 닫고 업데이터로 돌아가세요.").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(text)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(text)

        def setup(self):
            super().setup()
            self.connection.settimeout(3)

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 0.5
        redirect = f"http://127.0.0.1:{server.server_port}/"
        query = urllib.parse.urlencode({
            "client_id": client, "redirect_uri": redirect, "response_type": "code",
            "scope": SCOPE, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent select_account",
        })
        progress(tr("브라우저의 Google 로그인에서 백업 권한을 승인하세요."))
        if not webbrowser.open(f"{AUTHORIZE}?{query}", new=2):
            raise UpdateError(tr("Google 로그인 창을 열 수 없습니다."))
        deadline = time.monotonic() + 180
        while "code" not in result and time.monotonic() < deadline:
            server.handle_request()
    if not result.get("code"):
        raise UpdateError(tr("Google 계정 연결이 취소되었거나 시간이 초과되었습니다."))
    return result["code"], redirect, verifier


def connect_account(client_file, progress):
    client, secret = read_client(client_file)
    code, redirect, verifier = callback_code(client, progress)
    grant = oauth_token(client, secret, grant_type="authorization_code", code=code,
                        redirect_uri=redirect, code_verifier=verifier)
    if not grant.get("access_token") or not grant.get("refresh_token"):
        raise UpdateError(tr("Google Drive 백업을 위한 장기 로그인 권한을 받지 못했습니다."))
    query = urllib.parse.urlencode({"fields": "user(displayName,emailAddress)"})
    user = google_json(f"{DRIVE}/about?{query}", token=grant["access_token"]).get("user", {})
    label = user.get("emailAddress") or user.get("displayName") or tr("Google 계정")
    account = Account(client, secret, grant["refresh_token"], label)
    save_account(account)
    return account


def access_token(account):
    current = load_account()
    if current is None or (current.client_id, current.label) != (account.client_id, account.label):
        raise UpdateError(tr("이 PC에 연결한 Google 계정이 바뀌었습니다. 설정에서 계정을 확인하세요."))
    response = oauth_token(current.client_id, current.client_secret,
                           grant_type="refresh_token", refresh_token=current.refresh_token)
    token = response.get("access_token")
    if not isinstance(token, str) or not token:
        raise UpdateError(tr("Google Drive 접근 권한을 새로 받지 못했습니다. 계정을 다시 연결하세요."))
    fresh = response.get("refresh_token")
    if isinstance(fresh, str) and fresh and fresh != current.refresh_token:
        save_account(replace(current, refresh_token=fresh))
    return token


def drive_files(token, condition):
    options = {"q": f"trashed = false and {condition}", "fields": "nextPageToken,files(id,name,createdTime)",
               "pageSize": 100, "orderBy": "createdTime desc", "spaces": "drive"}
    while True:
        reply = google_json(f"{DRIVE}/files?{urllib.parse.urlencode(options)}", token=token)
        yield from reply.get("files", [])
        cursor = reply.get("nextPageToken")
        if not cursor:
            break
        options["pageToken"] = cursor


def tagged(value):
    return f"appProperties has {{ key='{TAG}' and value='{value}' }}"


def validate_settings(data):
    try:
        parsed = json.loads(data)
        mods, entries = settings_from_data(parsed)
        registrations = parsed.get("registrations")
        if not isinstance(registrations, list) or len(registrations) != len(entries):
            raise ValueError
        return mods, entries
    except (AttributeError, TypeError, ValueError) as error:
        raise UpdateError(tr("백업에 유효한 UserData/settings.json이 없습니다.")) from error


def read_settings_file(path):
    with path.open("rb") as source:
        data = source.read(MAX_SETTINGS + 1)
    if len(data) > MAX_SETTINGS:
        raise UpdateError(tr("UserData 설정 파일이 백업 크기 제한을 초과합니다."))
    return data


def make_archive(data):
    validate_settings(data)
    return compress_settings(data)


def compress_settings(data):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MEMBER, data)
    if output.tell() > MAX_ARCHIVE:
        raise UpdateError(tr("압축된 UserData가 백업 크기 제한을 초과합니다."))
    return output.getvalue()


def read_archive(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.namelist() != [MEMBER]:
                raise UpdateError(tr("UserData 설정 백업 형식이 올바르지 않습니다."))
            with archive.open(MEMBER) as source:
                raw = source.read(MAX_SETTINGS + 1)
    except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError) as error:
        raise UpdateError(tr("Google Drive 백업 ZIP을 읽을 수 없습니다.")) from error
    if len(raw) > MAX_SETTINGS:
        raise UpdateError(tr("압축된 UserData의 설정 파일이 너무 큽니다."))
    return validate_settings(raw)


def encode_json(value):
    return json.dumps(value, ensure_ascii=False).encode()


def create_folder(token, *, tag="folder", name="RimWorldGitHubUpdater UserData"):
    folder = next(drive_files(token, f"mimeType = '{FOLDER_TYPE}' and {tagged(tag)}"), None)
    if folder:
        return folder["id"]
    metadata = {"name": name, "mimeType": FOLDER_TYPE, "appProperties": {TAG: tag}}
    return google_json(f"{DRIVE}/files?fields=id", token=token, payload=encode_json(metadata),
                       content_type="application/json; charset=utf-8")["id"]


def upload_backup(account, source_file, progress):
    settings = read_settings_file(source_file)
    validate_settings(settings)
    digest = hashlib.sha256(settings).hexdigest()
    token = access_token(account)
    condition = f"{tagged('backup')} and appProperties has {{ key='settingsHash' and value='{digest}' }}"
    existing = next(drive_files(token, condition), None)
    if existing:
        return existing["name"], False
    progress(tr("Google Drive에 UserData를 업로드하는 중…"))
    archive = compress_settings(settings)
    name = f"UserData-{datetime.now():%Y-%m-%d_%H-%M-%S}-{digest[:8]}.zip"
    metadata = {"name": name, "parents": [create_folder(token)], "mimeType": "application/zip",
                "appProperties": {TAG: "backup", "settingsHash": digest}}
    boundary = secrets.token_hex(24).encode()
    body = (
        b"--" + boundary + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        + encode_json(metadata) + b"\r\n--" + boundary + b"\r\nContent-Type: application/zip\r\n\r\n"
        + archive + b"\r\n--" + boundary + b"--\r\n"
    )
    google_json(f"{UPLOAD}?uploadType=multipart&fields=id", token=token, payload=body,
                content_type=f"multipart/related; boundary={boundary.decode()}")
    return name, True


class RetryableUploadError(UpdateError):
    pass


def upload_exchange(url, token, method, body, headers):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "www.googleapis.com" or parts.path != "/upload/drive/v3/files":
        raise UpdateError(tr("Google Drive가 올바르지 않은 업로드 세션 주소를 반환했습니다."))
    request = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {token}", **headers,
    })
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as error:
        with error:
            if error.code == 308:
                return error.code, error.headers
            if error.code == 429 or 500 <= error.code < 600:
                raise RetryableUploadError(tr('Google Drive 업로드에서 일시 오류가 발생했습니다 (HTTP {0}).', error.code)) from None
            raise UpdateError(tr('Google Drive 모드 백업 실패 (HTTP {0}).', error.code)) from None
    except OSError as error:
        raise RetryableUploadError(tr("Google Drive 업로드 연결이 끊겼습니다.")) from error


def upload_mod_archive(account, source, filename, digest, progress):
    length = source.stat().st_size
    if not 0 < length <= MAX_DOWNLOAD or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise UpdateError(tr("백업할 모드 파일의 크기 또는 해시가 올바르지 않습니다."))
    token = access_token(account)
    condition = f"{tagged('mod-backup')} and appProperties has {{ key='archiveHash' and value='{digest}' }}"
    existing = next(drive_files(token, condition), None)
    if existing:
        return existing["name"], False

    progress(tr("Google Drive에 모드 원본을 백업하는 중…"))
    original = Path(filename)
    stem = original.stem.rstrip(" .")[:100] or "mod"
    name = f"{stem} - {datetime.now():%Y-%m-%d_%H-%M-%S}-{digest[:8]}{original.suffix}"
    metadata = {"name": name, "parents": [create_folder(token, tag="mod-folder", name=MOD_BACKUP_FOLDER)],
                "appProperties": {TAG: "mod-backup", "archiveHash": digest}}
    status, headers = upload_exchange(f"{UPLOAD}?uploadType=resumable&fields=id", token, "POST", encode_json(metadata), {
        "Content-Type": "application/json; charset=utf-8",
        "X-Upload-Content-Type": "application/octet-stream",
        "X-Upload-Content-Length": str(length),
    })
    session = headers.get("Location")
    if status != 200 or not session:
        raise UpdateError(tr("Google Drive 모드 백업 업로드 세션을 열 수 없습니다."))

    offset = attempts = 0
    with source.open("rb") as stream:
        while offset < length:
            stream.seek(offset)
            chunk = stream.read(min(UPLOAD_CHUNK, length - offset))
            if not chunk:
                raise UpdateError(tr("모드 원본을 읽는 중 파일 크기가 바뀌었습니다."))
            end = offset + len(chunk)
            try:
                status, headers = upload_exchange(session, token, "PUT", chunk, {
                    "Content-Type": "application/octet-stream",
                    "Content-Range": f"bytes {offset}-{end - 1}/{length}",
                })
            except RetryableUploadError:
                if attempts >= 2:
                    raise
                time.sleep(1 + attempts)
                status, headers = upload_exchange(session, token, "PUT", b"", {"Content-Range": f"bytes */{length}"})
            if status in (200, 201) and end == length:
                return name, True
            if status != 308:
                raise UpdateError(tr("Google Drive에서 모드 백업을 확인하지 못했습니다."))
            acknowledged = headers.get("Range")
            match = re.fullmatch(r"bytes=0-([0-9]+)", acknowledged) if acknowledged else None
            next_offset = int(match[1]) + 1 if match else 0
            if (acknowledged and not match) or not offset <= next_offset <= end or next_offset >= length:
                raise UpdateError(tr("Google Drive가 올바르지 않은 업로드 위치를 반환했습니다."))
            attempts = attempts + 1 if next_offset == offset else 0
            if attempts > 2:
                raise UpdateError(tr("Google Drive 모드 백업이 진행되지 않습니다. 원본 파일을 다시 적용해 주세요."))
            offset = next_offset
            progress(tr('Google Drive에 모드 원본 백업 중… {0}%', offset * 100 // length))
    raise UpdateError(tr("Google Drive에서 모드 백업 완료를 확인하지 못했습니다."))


def list_backups(account):
    token = access_token(account)
    return [Backup(item["id"], item["name"], item.get("createdTime", ""))
            for item in drive_files(token, tagged("backup"))]


def download_backup(account, backup):
    token = access_token(account)
    file_id = urllib.parse.quote(backup.file_id, safe="")
    data = google_request(f"{DRIVE}/files/{file_id}?alt=media", token=token)
    return data, read_archive(data)
