"""Git repository lookup and transactional RimWorld mod installation."""
import hashlib
import json
import ntpath
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from uuid import uuid4
from updater_i18n import tr, tx
import threading
from concurrent.futures import Future
from updater_download_progress import DownloadProgress

MARKER = ".rimworld-github-updater.json"
BACKUPS = "RimWorldGitHubUpdaterBackups"
INSTALL_COPY_PREFIX = ".rimworld-updater-"
INSTALL_COPY_NAME = re.compile(r"\.rimworld-updater-[0-9a-f]{32}", re.I)
BACKUP_TIMESTAMP = "%Y-%m-%d - %H-%M-%S"
BACKUP_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2} - \d{2}-\d{2}-\d{2}) - .+$")
MAX_DOWNLOAD = 1024 ** 3
MAX_EXTRACTED = 2 * MAX_DOWNLOAD
MAX_ARCHIVE_MEMBERS = 50_000
MAX_XML = 1024 ** 2
CHUNK = 1024 ** 2
API_LIMIT = 8 * CHUNK
ARCHIVE_SUFFIXES = (".zip", ".rar", ".7z")
IMAGE_ARCHIVE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
EXTERNAL_ARCHIVE_TYPES = {b"7z\xbc\xaf\x27\x1c": "7z", b"Rar!\x1a\x07\x01\x00": "Rar5",
                          b"Rar!\x1a\x07\x00": "Rar"}
EXTERNAL_ARCHIVE_SIGNATURE = re.compile(b"|".join(map(re.escape, EXTERNAL_ARCHIVE_TYPES)))
ARCHIVE_LIST_LIMIT = 32 * CHUNK
MOD_FILE_TYPES = {
    "assemblies": {".dll"},
    "defs": {".xml"},
    "patches": {".xml"},
    "textures": {".png", ".jpg", ".jpeg", ".dds", ".tga", ".psd"},
    "languages": {".xml", ".txt"},
    "sounds": {".ogg", ".wav", ".mp3"},
    "scenarios": {".rsc", ".xml"},
}
CONTENT_FOLDERS = set(MOD_FILE_TYPES)
VERSION_FOLDER = re.compile(r"[1-9][0-9]*\.(?:0|[1-9][0-9]*)")
GITHUB_HOSTS = {
    "www.github.com",
    "api.github.com", "github.com", "codeload.github.com", "objects.githubusercontent.com",
    "release-assets.githubusercontent.com", "github-releases.githubusercontent.com",
}
GITLAB_HOSTS = {"gitlab.com", "gitgud.io"}
GITEA_HOSTS = {"codeberg.org", "code.forgejo.org", "gitea.com"}
LOVERSLAB_HOSTS = {"loverslab.com", "www.loverslab.com"}
LOVERSLAB_FILE = re.compile(r"/files/file/([1-9][0-9]{0,14})(?:-([^/]+))?/?")
DRIVE_HOST = "drive.google.com"
DRIVE_FILE_PREFIX = DRIVE_HOST + "/file/d/"
DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
MEGA_HOSTS = {"mega.nz", "www.mega.nz", "mega.co.nz", "www.mega.co.nz"}
MEGA_FILE_PREFIX = "mega.nz/file/"
MEGA_ID = re.compile(r"[A-Za-z0-9_-]{8}")
MEGA_FILE_KEY = re.compile(r"[A-Za-z0-9_-]{43}")
COMMUNITY_HOSTS = {"arca.live", "www.arca.live", "gall.dcinside.com", "m.dcinside.com"}
ARCA_IMAGE_HOSTS = {"ac-o.arca.live", "ac.namu.la", "ac-p.namu.la"} | {
    f"ac-p{number}.namu.la" for number in range(1, 17)
}
DC_ORIGINAL_HOST = "image.dcinside.com"
COMMUNITY_ORIGINAL_HOSTS = ARCA_IMAGE_HOSTS | {DC_ORIGINAL_HOST}
HOST_ALIASES = {f"www.{host}": host for host in GITLAB_HOSTS | GITEA_HOSTS | {"github.com"}}
PUBLIC_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*")
COMMIT_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
RESERVED_NAME = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", re.I)
INVALID_FOLDER_CHARS = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


class UpdateError(Exception):
    pass


class Cancelled(UpdateError):
    pass


class AccessDenied(UpdateError):
    pass


class ArchiveFormatRejected(UpdateError):
    pass


class PackageMismatch(UpdateError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    key: str
    digest: str = ""
    date: str = ""
    source_host: str = "github.com"


@dataclass(frozen=True)
class Remote:
    repo: str
    label: str
    date: str
    assets: tuple[Asset, ...]
    version: str = ""


@dataclass(frozen=True)
class ModInfo:
    package_id: str
    name: str
    versions: frozenset[str]
    source_urls: tuple[str, ...] = field(default=(), compare=False)
    generated_about: bool = False


@dataclass(frozen=True)
class ModBackup:
    directory: Path
    info: ModInfo
    saved_at: datetime
    original_folder: str = ""
    version: str = ""


@dataclass(frozen=True)
class PreparedArchive:
    source: Path
    source_repo: str
    path: Path
    digest: str
    payloads: list
    candidates: tuple[ModInfo, ...]
    resources: ExitStack = field(repr=False, compare=False)

    def close(self):
        self.resources.close()


@dataclass(frozen=True)
class ExtractedEntry:
    path: Path
    file_size: int
    directory: bool

    def is_dir(self):
        return self.directory


class ExtractedArchive:
    @staticmethod
    def open(entry):
        return entry.path.open("rb")


def repo_slug(value):
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urllib.parse.urlsplit(value)
    if parts.netloc.lower() in LOVERSLAB_HOSTS:
        return loverslab_page(value)[0]
    if parts.netloc.lower() == DRIVE_HOST:
        return drive_page(value)[0]
    if parts.netloc.lower() in MEGA_HOSTS:
        return mega_page(value, require_key=False)[0]
    if parts.netloc.lower() in COMMUNITY_HOSTS:
        return community_page(value)[0]
    if parts.netloc.lower() in COMMUNITY_ORIGINAL_HOSTS:
        return community_original_page(value)[0]
    host = HOST_ALIASES.get(parts.netloc.lower(), parts.netloc.lower())
    path = [urllib.parse.unquote(item) for item in parts.path.strip("/").split("/")]
    if parts.scheme != "https" or not PUBLIC_HOST.fullmatch(host):
        raise UpdateError(tr("공개 HTTPS 저장소 주소를 입력하세요. 예: https://gitgud.io/제작자/저장소"))
    if any(host.startswith(domain + ".") for domain in {"github.com", "gitgud.io", "gitlab.com", "codeberg.org"}):
        raise UpdateError(tr("저장소 주소의 도메인을 확인하세요."))
    if host not in GITEA_HOSTS | {"github.com"} and "-" in path:
        separator = path.index("-")
        if path[separator + 1:separator + 2] not in (["releases"], ["tags"], ["archive"], ["tree"]):
            raise UpdateError(tr("저장소 또는 릴리스 페이지 주소를 입력하세요."))
        path = path[:separator]
    elif host in GITEA_HOSTS | {"github.com"} and len(path) > 2 and path[2] == "releases":
        path = path[:2]
    elif host == "github.com" or host in GITEA_HOSTS:
        if len(path) != 2:
            raise UpdateError(tr("저장소 또는 릴리스 페이지 주소를 입력하세요."))
    path[-1] = path[-1].removesuffix(".git")
    if len(path) < 2 or any(
        not re.fullmatch(r"[A-Za-z0-9_.-]+", item) or item in {".", "..", "-"} for item in path
    ):
        raise UpdateError(tr("저장소의 그룹 이름과 프로젝트 이름을 확인하세요."))
    if host == "github.com" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", path[0]):
        raise UpdateError(tr("GitHub 저장소의 제작자 이름을 확인하세요."))
    slug = "/".join(path)
    return slug if host == "github.com" else f"{host}/{slug}"


def repository_url(repo):
    if repo.startswith("loverslab.com/"):
        return f"https://www.{repo}/"
    if repo.startswith(DRIVE_FILE_PREFIX):
        return f"https://{repo}/view"
    if repo.partition("/")[0] in COMMUNITY_HOSTS | COMMUNITY_ORIGINAL_HOSTS:
        return f"https://{repo}"
    first, _, rest = repo.partition("/")
    # Older settings and markers already store GitHub as owner/repository.
    return "https://" + (repo if "." in first and "/" in rest else f"github.com/{repo}")


def repository_key(repo):
    if repo.startswith((DRIVE_FILE_PREFIX, MEGA_FILE_PREFIX)) or repo.partition("/")[0] in COMMUNITY_ORIGINAL_HOSTS:
        return repo
    return repo.casefold()


def arca_original_page(value):
    value = value.strip().replace(r"\&", "&")
    parts = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
    host = parts.netloc.lower()
    if (parts.scheme != "https" or host not in ARCA_IMAGE_HOSTS
            or Path(parts.path).suffix.lower() not in IMAGE_ARCHIVE_SUFFIXES):
        raise UpdateError(tr("아카라이브의 원본 이미지 HTTPS 주소를 입력하세요."))
    query = "&".join(
        field for field in parts.query.split("&")
        if field and urllib.parse.unquote_plus(field.partition("=")[0]).lower() != "type"
    )
    query = f"{query}&type=orig" if query else "type=orig"
    return host + parts.path, parts._replace(netloc=host, query=query, fragment="").geturl()


def community_original_page(value):
    value = value.strip().replace(r"\&", "&")
    parts = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
    if parts.netloc.lower() != DC_ORIGINAL_HOST:
        return arca_original_page(value)
    params = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    if parts.scheme == "https" and parts.path.lower() == "/download.php" and params.keys() == {"no", "f_no"}:
        tokens, names = params["no"], params["f_no"]
        if (len(tokens) == len(names) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,512}", tokens[0])
                and Path(names[0]).suffix.lower() in IMAGE_ARCHIVE_SUFFIXES and safe_folder_name(names[0])):
            query = urllib.parse.urlencode({"no": tokens[0], "f_no": names[0]})
            repo = f"{DC_ORIGINAL_HOST}/download.php?{query}"
            return repo, f"https://{repo}"
    raise UpdateError(tr("디시인사이드에서 원본 다운로드 이미지 주소를 복사해 주세요."))


def community_page(value):
    value = value.strip()
    parts = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
    host = parts.netloc.lower()
    path = parts.path.rstrip("/")
    if parts.scheme == "https" and host in {"arca.live", "www.arca.live"}:
        post = re.fullmatch(r"/b/([a-zA-Z0-9_-]{1,80})/([1-9][0-9]{0,17})", path)
        if post:
            repo = f"arca.live/b/{post[1].lower()}/{post[2]}"
            return repo, f"https://{repo}"
    if parts.scheme == "https" and host in {"gall.dcinside.com", "m.dcinside.com"}:
        route = re.fullmatch(r"/(?:(mgallery|mini|person)/)?board/view", path)
        if route:
            query = urllib.parse.parse_qs(parts.query)
            boards, numbers = query.get("id", []), query.get("no", [])
            if (len(boards) == len(numbers) == 1 and re.fullmatch(r"[a-zA-Z0-9_]{1,80}", boards[0])
                    and re.fullmatch(r"[1-9][0-9]{0,17}", numbers[0])):
                category = f"{route[1]}/" if route[1] else ""
                repo = f"gall.dcinside.com/{category}board/view/?id={boards[0].lower()}&no={numbers[0]}"
                return repo, f"https://{repo}"
        if host == "m.dcinside.com":
            post = re.fullmatch(r"/(?:board|mini|person)/([a-zA-Z0-9_]{1,80})/([1-9][0-9]{0,17})", path)
            if post:
                repo = f"m.dcinside.com{path.lower()}"
                return repo, f"https://{repo}"
    raise UpdateError(tr("디시인사이드 또는 아카라이브의 게시글 HTTPS 주소를 입력하세요."))


def drive_page(value):
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme == "https" and parts.netloc.lower() == DRIVE_HOST:
        query = urllib.parse.parse_qs(parts.query)
        match = re.fullmatch(r"/file/(?:u/[0-9]+/)?d/([^/]+)(?:/(?:view|edit|preview))?/?", parts.path)
        file_id = match[1] if match else ""
        if parts.path in {"/open", "/uc"} and len(query.get("id", ())) == 1:
            file_id = query["id"][0]
        keys = query.get("resourcekey", ())
        if DRIVE_ID.fullmatch(file_id) and (not keys or len(keys) == 1 and DRIVE_ID.fullmatch(keys[0])):
            repo = DRIVE_FILE_PREFIX + file_id
            suffix = f"?resourcekey={keys[0]}" if keys else ""
            return repo, repository_url(repo) + suffix
    raise UpdateError(tr("구글 드라이브의 개별 파일 공유 링크를 입력하세요. 폴더 링크는 지원하지 않습니다."))


def mega_page(value, *, require_key=True):
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "https" or parts.netloc.lower() not in MEGA_HOSTS:
        raise UpdateError(tr("유효한 MEGA 공유 주소를 입력하세요."))
    modern = re.fullmatch(r"/file/([^/]+)/?", parts.path)
    legacy = re.fullmatch(r"!([^!]+)!([^!]+)", parts.fragment) if parts.path in ("", "/") else None
    if modern:
        file_id, key = modern[1], parts.fragment
    elif legacy:
        file_id, key = legacy.groups()
    else:
        raise UpdateError(tr("MEGA의 개별 파일 공유 링크를 입력하세요."))
    if not MEGA_ID.fullmatch(file_id):
        raise UpdateError(tr("MEGA 링크의 파일 ID를 확인하세요."))
    if not MEGA_FILE_KEY.fullmatch(key) and (require_key or key):
        raise UpdateError(tr("복호화 키(# 뒤 문자열)가 포함된 전체 MEGA 링크를 입력하세요."))
    repo = MEGA_FILE_PREFIX + file_id
    suffix = f"#{key}" if key else ""
    return repo, f"https://{repo}{suffix}"


def loverslab_page(value):
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urllib.parse.urlsplit(value)
    match = LOVERSLAB_FILE.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc.lower() not in LOVERSLAB_HOSTS or not match:
        raise UpdateError(tr("LoversLab의 모드 파일 페이지 주소를 입력하세요. 예: /files/file/12345-mod-name/"))
    file_id, slug = match.groups()
    key = f"loverslab.com/files/file/{file_id}"
    if not slug:
        return key, repository_url(key)
    slug = urllib.parse.unquote(slug)
    if not re.fullmatch(r"[^/\\\\\x00-\x20\x7f?#]+", slug):
        raise UpdateError(tr("LoversLab 파일 주소의 이름 부분을 확인하세요."))
    return key, f"https://www.{key}-{urllib.parse.quote(slug)}/"


def download_hosts(host):
    if host == "github.com":
        return GITHUB_HOSTS
    hosts = {host} | {alias for alias, canonical in HOST_ALIASES.items() if canonical == host}
    if host == "gitgud.io":
        hosts.update({"ggdl.io", "www.ggdl.io"})
    elif host == "gitlab.com":
        hosts.add("storage.googleapis.com")
    return hosts


def validate_url(url, hosts=GITHUB_HOSTS):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc.lower() not in hosts:
        raise UpdateError(tr("등록한 저장소에서 허용하는 HTTPS 다운로드 주소가 아닙니다."))


class AllowedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url, accept, hosts=GITHUB_HOSTS):
    validate_url(url, hosts)
    headers = {"User-Agent": "RimWorld-Git-Updater/3.1", "Accept": accept}
    if accept in ("application/json", "application/vnd.github+json"):
        headers["Cache-Control"] = "no-cache"
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.build_opener(AllowedRedirect(hosts)).open(req, timeout=30)


# Share live requests, cache only project metadata. A branch/tip is always read fresh.
_api_lock = threading.Lock()
_inflight = {}
_projects = {}


def api_json(path, missing=False, *, host="github.com", probe=False):
    key = (host, path, missing, probe)
    project = host == "gitgud.io" and re.fullmatch(r"api/v4/projects/[^/]+", path)
    with _api_lock:
        if project and key in _projects and time.monotonic() < _projects[key][0]:
            return _projects[key][1]
        future = _inflight.get(key)
        leader = future is None
        if leader:
            future = _inflight[key] = Future()
    if not leader:
        return future.result()
    try:
        for attempt in range(2):
            try:
                data = _api_once(path, missing, host=host, probe=probe)
                break
            except UpdateError as exc:
                cause = exc.__cause__
                transient = (cause.code in (408, 500, 502, 503, 504)
                             if isinstance(cause, urllib.error.HTTPError) else isinstance(cause, OSError))
                if attempt or not transient:
                    raise
                time.sleep(0.6)
        if project and isinstance(data, dict) and data.get("id"):
            with _api_lock:
                if len(_projects) >= 512:
                    _projects.clear()
                _projects[key] = time.monotonic() + 300, data
        future.set_result(data)
        return data
    except BaseException as exc:
        future.set_exception(exc)
        raise
    finally:
        with _api_lock:
            del _inflight[key]


def _api_once(path, missing=False, *, host="github.com", probe=False):
    origin = "api.github.com" if host == "github.com" else host
    accept = "application/vnd.github+json" if host == "github.com" else "application/json"
    try:
        api_hosts = {origin} | {alias for alias, canonical in HOST_ALIASES.items() if canonical == origin}
        with request(f"https://{origin}/{path}", accept, api_hosts) as reply:
            body = reply.read(API_LIMIT + 1)
        if len(body) > API_LIMIT:
            raise UpdateError(tr("저장소 API 응답이 너무 큽니다."))
        return json.loads(body)
    except urllib.error.HTTPError as exc:
        if missing and exc.code == 404:
            return None
        if exc.code == 404:
            raise UpdateError(tr('공개 저장소 또는 배포 정보를 찾을 수 없습니다. {0}', host)) from exc
        if exc.code == 429 or (exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0"):
            raise UpdateError(tr('{0} 조회 한도에 도달했습니다. 잠시 후 다시 시도하세요.', host)) from exc
        if probe and exc.code in (401, 403, 405):
            return None
        if exc.code in (401, 403):
            raise UpdateError(tr('{0}에서 공개 API 접근을 거부했습니다 (HTTP {1}).', host, exc.code)) from exc
        raise UpdateError(tr('{0} 조회 실패 (HTTP {1})', host, exc.code)) from exc
    except ValueError as exc:
        if probe:
            return None
        raise UpdateError(tr('{0}가 JSON 저장소 정보를 반환하지 않았습니다.', host)) from exc
    except OSError as exc:
        raise UpdateError(tr('{0}에 연결할 수 없습니다. {1}', host, exc)) from exc


def commit_sha(value):
    if not isinstance(value, str) or not COMMIT_SHA.fullmatch(value):
        raise UpdateError(tr("저장소의 커밋 정보를 확인할 수 없습니다."))
    return value


def commit_archive(repo, commit):
    sha = commit_sha(commit["sha"])
    return Asset("저장소 ZIP", f"https://api.github.com/repos/{repo}/zipball/{sha}", f"commit:{sha}")


def preferred_branch(path, default_branch, *, host="github.com"):
    for name in dict.fromkeys(("master", default_branch)):
        if name:
            branch = api_json(f"{path}/{urllib.parse.quote(name, safe='')}", missing=True, host=host)
            if branch is not None:
                return name, branch["commit"]
    return None


def branch_label(name, sha):
    label = "브랜치" if name == "master" else "기본 브랜치"
    return f"{label} {name} · {sha[:8]}"


def release_assets(host, items, *, key_prefix="asset"):
    assets = []
    for item in items:
        name = item.get("name") or ""
        url = item.get("browser_download_url") or ""
        if not name.lower().endswith(ARCHIVE_SUFFIXES) or item.get("state", "uploaded") != "uploaded":
            continue
        try:
            validate_url(url, download_hosts(host))
        except (ValueError, UpdateError):
            continue
        date = item.get("updated_at") or ""
        assets.append(Asset(name, url, f"{key_prefix}:{item['id']}:{date}", item.get("digest") or "", date, host))
    return tuple(assets)


def lookup_github(repo):
    metadata = api_json(f"repos/{repo}")
    canonical = repo_slug("https://github.com/" + metadata["full_name"])
    path = f"repos/{canonical}"
    selected = preferred_branch(f"{path}/branches", metadata["default_branch"])
    if selected:
        branch, commit = selected
        asset = commit_archive(canonical, commit)
        return Remote(canonical, branch_label(branch, commit["sha"]),
                      commit["commit"]["committer"]["date"], (asset,))
    release = api_json(f"{path}/releases/latest", missing=True)
    if release:
        tag = release["tag_name"]
        assets = release_assets("github.com", release["assets"])
        if not assets:
            commit = api_json(f"{path}/commits/{urllib.parse.quote(tag, safe='')}")
            assets = (commit_archive(canonical, commit),)
        return Remote(canonical, f"정식 릴리스 {tag}", release["published_at"], assets)
    raise UpdateError(tr("저장소에서 브랜치나 정식 릴리스를 찾을 수 없습니다."))


def gitlab_assets(host, project_path, release, commit):
    date = release["released_at"]
    tag = release["tag_name"]
    assets = []
    for link in release.get("assets", {}).get("links", []):
        name = link.get("name") or ""
        urls = (link.get("direct_asset_url"), link.get("url"))
        if not name.lower().endswith(ARCHIVE_SUFFIXES) and not any(
            url and urllib.parse.urlsplit(url).path.casefold().endswith(ARCHIVE_SUFFIXES) for url in urls
        ):
            continue
        for url in filter(None, urls):
            try:
                validate_url(url, download_hosts(host))
            except (ValueError, UpdateError):
                continue
            asset_name = name or urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
            # GitLab links can be edited in place without getting a new link ID.
            source = hashlib.sha256(url.encode()).hexdigest()
            key = f"gitlab:{host}:{project_path}:{tag}:{commit}:{link.get('id', '')}:{date}:{source}"
            assets.append(Asset(asset_name, url, key, source_host=host))
            break
    return tuple(assets)


def gitgud_head(api, branch, commit):
    """Check a branch against its tip. Never choose a release by comparing author dates."""
    branch_sha = commit_sha(commit["id"])
    ref = urllib.parse.quote(branch, safe="")
    latest = api_json(f"{api}/repository/commits/{ref}?stats=false", host="gitgud.io")
    latest_sha = commit_sha(latest["id"])
    if branch_sha == latest_sha:
        return latest
    # During a push, or with an out-of-date response, consult the history in topological order.
    history = api_json(f"{api}/repository/commits?ref_name={ref}&order=topo&per_page=1", host="gitgud.io")
    if isinstance(history, list) and history and commit_sha(history[0]["id"]) in {branch_sha, latest_sha}:
        return history[0]
    raise UpdateError(tr("GitGud의 브랜치와 커밋 기록이 다릅니다. 잠시 후 다시 확인하세요."))


def lookup_gitlab(host, path, project):
    project_id = str(project.get("id", ""))
    if not project_id.isascii() or not project_id.isdecimal():
        raise UpdateError(tr("GitLab 프로젝트 ID를 확인할 수 없습니다."))
    api = f"api/v4/projects/{project_id}"
    canonical = repo_slug(f"https://{host}/" + (project.get("path_with_namespace") or path))
    selected = preferred_branch(f"{api}/repository/branches", project["default_branch"], host=host)
    assets = ()
    if selected:
        branch, commit = selected
        if host == "gitgud.io":
            commit = gitgud_head(api, branch, commit)
        sha = commit_sha(commit["id"])
        label, date = branch_label(branch, sha), commit["committed_date"]
        if not isinstance(date, str) or datetime.fromisoformat(date.replace("Z", "+00:00")).tzinfo is None:
            raise UpdateError(tr("저장소의 커밋 정보를 확인할 수 없습니다."))
    else:
        release = api_json(f"{api}/releases/permalink/latest", missing=True, host=host)
        if not release or release.get("upcoming_release"):
            # Older GitLab instances may expose releases only through the list endpoint.
            releases = api_json(f"{api}/releases?per_page=20", missing=True, host=host) or []
            release = next((item for item in releases if not item.get("upcoming_release")), None)
        if release:
            ref = release["tag_name"]
            commit = release.get("commit") or api_json(f"{api}/repository/commits/{urllib.parse.quote(ref, safe='')}", host=host)
            sha = commit_sha(commit["id"])
            assets = gitlab_assets(host, project_id, release, sha)
            label, date = f"정식 릴리스 {ref}", release["released_at"]
        else:
            tags = api_json(f"{api}/repository/tags?order_by=updated&sort=desc&per_page=1", missing=True, host=host) or []
            if not tags:
                raise UpdateError(tr("저장소에서 브랜치, 정식 릴리스 또는 태그를 찾을 수 없습니다."))
            tag = tags[0]
            commit = tag["commit"]
            sha = commit_sha(commit["id"])
            label = f"태그 {tag['name']}"
            date = tag.get("created_at") or commit["committed_date"]
    if not assets:
        assets = (Asset("저장소 ZIP", f"https://{host}/{api}/repository/archive.zip?sha={sha}",
                        f"commit:{sha}", source_host=host),)
    return Remote(canonical, label, date, assets)


def lookup_gitea(host, path, project):
    canonical = repo_slug(f"https://{host}/" + (project.get("full_name") or path))
    api = f"api/v1/repos/{canonical.partition('/')[2]}"
    selected = preferred_branch(f"{api}/branches", project["default_branch"], host=host)
    if selected:
        ref, commit = selected
        sha = commit_sha(commit["id"])
        label, date = branch_label(ref, sha), commit.get("timestamp") or ""
    else:
        release = api_json(f"{api}/releases/latest", missing=True, host=host)
        if not release:
            raise UpdateError(tr("저장소에서 브랜치나 정식 릴리스를 찾을 수 없습니다."))
        ref = release["tag_name"]
        label = f"정식 릴리스 {ref}"
        date = release.get("published_at") or release["created_at"]
        assets = release_assets(host, release.get("assets", []), key_prefix=f"asset:{host}")
        if assets:
            return Remote(canonical, label, date, assets)
        commit = api_json(f"{api}/git/commits/{urllib.parse.quote(ref, safe='')}", host=host)
        sha = commit_sha(commit["sha"])
    asset = Asset("저장소 ZIP", f"https://{host}/{api}/archive/{sha}.zip", f"commit:{sha}", source_host=host)
    return Remote(canonical, label, date, (asset,))


def lookup(value):
    repo = repo_slug(value)
    parsed = urllib.parse.urlsplit(repository_url(repo))
    host, path = parsed.netloc, parsed.path.lstrip("/")
    try:
        if host == "github.com":
            return lookup_github(path)
        if host not in GITEA_HOSTS:
            project_path = urllib.parse.quote(path, safe="")
            project = api_json(f"api/v4/projects/{project_path}", missing=True, host=host, probe=host not in GITLAB_HOSTS)
            if isinstance(project, dict) and "id" in project and "default_branch" in project:
                try:
                    return lookup_gitlab(host, path, project)
                except (UpdateError, TypeError, KeyError, ValueError):
                    with _api_lock:
                        _projects.pop((host, f"api/v4/projects/{project_path}", True, False), None)
                    raise
        if host not in GITLAB_HOSTS and path.count("/") == 1:
            project = api_json(f"api/v1/repos/{path}", missing=True, host=host, probe=host not in GITEA_HOSTS)
            if isinstance(project, dict) and "default_branch" in project:
                return lookup_gitea(host, path, project)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise UpdateError(tr('{0}에서 받은 저장소 또는 배포 정보가 올바르지 않습니다.', host)) from exc
    raise UpdateError(tr('{0}에서 공개 저장소를 찾지 못했습니다. 주소와 GitLab·Gitea·Forgejo API 지원 여부를 확인하세요.', host))


def display_date(value):
    if not value:
        return tr("확인할 수 없음")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")


def archive_response(asset):
    hosts = download_hosts(asset.source_host)
    try:
        return request(asset.url, "application/octet-stream", hosts)
    except urllib.error.HTTPError as exc:
        if exc.code not in (406, 415):
            raise
        exc.close()
    return request(asset.url, "*/*", hosts)


def download(asset, destination, progress=None):
    try:
        with archive_response(asset) as reply:
            digest = copy_archive(reply, destination, progress=progress)
        if asset.digest.startswith("sha256:") and digest != asset.digest[7:].casefold():
            raise UpdateError(tr("내려받은 압축 파일의 SHA-256이 배포 정보의 값과 일치하지 않습니다."))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise AccessDenied(tr('{0}에서 압축 파일 다운로드를 거부했습니다 (HTTP {1}).', asset.source_host, exc.code)) from exc
        if exc.code in (406, 415):
            raise ArchiveFormatRejected(
                tr('{0}에서 다운로드 요청 형식을 거부했습니다 (HTTP {1}).', asset.source_host, exc.code)
            ) from exc
        raise UpdateError(tr('다운로드 실패 (HTTP {0}). 날짜를 다시 확인한 뒤 시도하세요.', exc.code)) from exc


def require_space(directory, size):
    free = shutil.disk_usage(directory).free
    if size > free:
        raise UpdateError(tx("디스크 공간 부족 · 필요 {0:.1f} MiB / 여유 {1:.1f} MiB",
                             "Low disk space · need {0:.1f} MiB / free {1:.1f} MiB", size / CHUNK, free / CHUNK))


def copy_archive(source, destination, *, progress=None):
    digest = hashlib.sha256()
    size = 0
    total = None
    read = source.read
    report_at = 0
    if progress is not None:
        length = getattr(source, "headers", {}).get("Content-Length", "")
        if isinstance(length, str) and re.fullmatch(r"[0-9]{1,16}", length.strip()):
            total = int(length)
        read = getattr(source, "read1", read)
        if total:
            require_space(destination.parent, total)
        progress(DownloadProgress(0, total))
    with destination.open("xb") as output:
        for chunk in iter(lambda: read(CHUNK), b""):
            size += len(chunk)
            if size > MAX_DOWNLOAD:
                raise UpdateError(tr("압축 파일이 1GB를 초과합니다."))
            output.write(chunk)
            digest.update(chunk)
            if progress is not None:
                now = time.monotonic()
                if now >= report_at and (total is None or size < total):
                    progress(DownloadProgress(size, total))
                    report_at = now + 0.15
    if total is not None and total != size:
        raise UpdateError(tr("실제로 받은 파일 크기가 서버의 안내와 다릅니다."))
    if progress is not None:
        progress(DownloadProgress(size, size))
    return digest.hexdigest()


def parse_about(data):
    if len(data) > MAX_XML or b"<!doctype" in data.replace(b"\x00", b"").lower():
        raise UpdateError(tr("About.xml 형식이 올바르지 않습니다."))
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise UpdateError(tr('About.xml을 읽을 수 없습니다. {0}', exc)) from exc
    package_id = (root.findtext("packageId") or "").strip().casefold()
    if root.tag != "ModMetaData" or not package_id:
        raise UpdateError(tr("About.xml에 유효한 ModMetaData와 packageId가 필요합니다."))
    versions = frozenset(node.text.strip() for node in root.findall("./supportedVersions/li") if node.text)
    source_urls = tuple(value.strip() for tag in ("url", "repositoryUrl", "downloadUrl", "sourceUrl")
                        if (value := root.findtext(tag)) and value.strip())
    return ModInfo(package_id, (root.findtext("name") or package_id).strip(), versions, source_urls)


def is_link(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def io_path(path):
    """Use extended absolute paths for deep trees without changing saved or displayed paths."""
    if not isinstance(path, PureWindowsPath) or not path.is_absolute():
        return path
    raw = str(path)
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    raw = ntpath.normpath(raw)
    if raw.startswith("\\\\"):
        return type(path)("\\\\?\\UNC\\" + raw[2:])
    return type(path)("\\\\?\\" + raw)


@contextmanager
def archive_workspace(parent, prefix):
    # TemporaryDirectory also needs the prefix when removing deeply nested files.
    # Keep conventional paths for external archivers and archive callbacks.
    with tempfile.TemporaryDirectory(prefix=prefix, dir=io_path(parent)) as scratch:
        yield parent / Path(scratch).name


def windows_units(text):
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def installed_info(folder):
    about = folder / "About" / "About.xml"
    if is_link(folder) or is_link(about.parent) or is_link(about):
        raise UpdateError(tr("연결된 모드 폴더는 업데이트할 수 없습니다."))
    with about.open("rb") as file:
        return parse_about(file.read(MAX_XML + 1))


def mods_root(value):
    path = Path(value.strip())
    if not value.strip() or not path.is_absolute() or not path.is_dir() or path.name.casefold() != "mods":
        raise UpdateError(tr("RimWorld 설치 폴더 안의 로컬 Mods 폴더를 선택하세요."))
    if is_link(path):
        raise UpdateError(tr("연결된 Mods 폴더는 업데이트할 수 없습니다."))
    path = path.resolve()
    if path.name.casefold() != "mods" or "workshop" in {part.casefold() for part in path.parts}:
        raise UpdateError(tr("RimWorld 설치 폴더 안의 로컬 Mods 폴더를 선택하세요."))
    return path


def find_mods(root):
    with os.scandir(root) as entries:
        for entry in entries:
            try:
                if not INSTALL_COPY_NAME.fullmatch(entry.name) and entry.is_dir():
                    folder = Path(entry.path)
                    yield folder, installed_info(folder)
            except (OSError, UpdateError):
                continue


def load_marker(folder):
    try:
        file = folder / MARKER
        if is_link(file):
            return {}
        metadata = file.stat()
        limit = 16 * 1024
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
            return {}
        with file.open("rb") as marker:
            raw = marker.read(limit + 1)
        if len(raw) > limit:
            return {}
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def known_installations(root, remote, asset):
    results = []
    for folder, info in find_mods(root):
        marker = load_marker(folder)
        repo = marker.get("repo")
        if isinstance(repo, str) and repository_key(repo) == repository_key(remote.repo):
            results.append((info.name, marker.get("label", ""), marker.get("key") == asset.key))
    return results


def zip_members(archive):
    if len(archive.filelist) > MAX_ARCHIVE_MEMBERS:
        raise UpdateError(tr("ZIP에 파일이 너무 많습니다."))
    members = {}
    total = 0
    for entry in archive.infolist():
        filename = entry.orig_filename
        parts = member_path(filename[:-1] if entry.is_dir() else filename)
        mode = stat.S_IFMT(entry.external_attr >> 16)
        if mode not in {0, stat.S_IFREG, stat.S_IFDIR} or entry.flag_bits & 1:
            raise UpdateError(tr("ZIP에 연결 파일, 특수 파일 또는 암호화된 항목이 있습니다."))
        total += entry.file_size
        if total > MAX_EXTRACTED:
            raise UpdateError(tr("ZIP의 압축 해제 크기가 2GB를 초과합니다."))
        key = tuple(part.casefold() for part in parts)
        previous = members.get(key)
        if previous is not None:
            raise UpdateError(tr("ZIP에 윈도우에서 이름이 겹치는 항목이 있습니다."))
        members[key] = (parts, entry)
    return members


def member_path(value):
    parts = tuple(value.split("/"))
    if not all(safe_folder_name(part) for part in parts):
        raise UpdateError(tr("압축 파일에 윈도우에서 사용할 수 없는 경로가 있습니다."))
    if any(len(part) * 2 > 255 and windows_units(part) > 255 for part in parts):
        raise UpdateError(tr("압축 파일 안의 개별 파일명 또는 폴더명이 Windows의 255자 제한을 초과합니다. {0}", value))
    return parts


def windows_archiver_executable(directory, executable):
    folders = [Path(os.environ[key]) / directory for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
               if os.environ.get(key)]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        folders.extend((Path(local_appdata) / "Programs" / directory, Path(local_appdata) / directory))
    folders.extend(Path(item.strip('"')) for item in os.environ.get("PATH", "").split(os.pathsep))
    return next((str(folder / executable) for folder in folders
                 if folder.is_absolute() and (folder / executable).is_file()), None)


def seven_zip_executable():
    if os.name != "nt":
        return shutil.which("7zz") or shutil.which("7z")
    return windows_archiver_executable("7-Zip", "7z.exe")


def bandizip_executable():
    return windows_archiver_executable("Bandizip", "bz.exe") if os.name == "nt" else None


def seven_zip_run(executable, path, kind, action, output=None):
    switches = [f"-t{kind}", "-sccUTF-8", "-bsp0", "-y"]
    if output:
        switches.extend([f"-o{output}", "-aos", "-bso0"])
    else:
        switches.extend(["-slt", "-ba"])
    return run_archiver(executable, "7-Zip", action, [*switches, "--", str(path)])


def bandizip_run(executable, path, action, output=None):
    switches = ["-consolemode:utf8"]
    if output is None:
        switches.append("-list:s")
    else:
        switches.extend([f"-o:{output}", "-aos", "-y"])
    return run_archiver(executable, tr("반디집"), action, [*switches, "-", str(path)])


def run_archiver(executable, name, action, arguments):
    with tempfile.TemporaryFile() as log:
        try:
            result = subprocess.run([executable, action, *arguments], cwd=Path(executable).parent,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.DEVNULL, timeout=300,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except subprocess.TimeoutExpired as exc:
            raise UpdateError(tr('{0} 처리 시간이 초과되었습니다.', name)) from exc
        if result.returncode:
            raise UpdateError(tr('{0}에서 압축 파일을 처리하지 못했습니다 (코드 {1}). 암호나 분할 파일이 필요 없는 완전한 파일을 선택하세요.', name, result.returncode))
        if action != "l":
            return ""
        log.seek(0)
        data = log.read(ARCHIVE_LIST_LIMIT + 1)
        if len(data) > ARCHIVE_LIST_LIMIT:
            raise UpdateError(tr("압축 파일의 목록이 너무 큽니다."))
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UpdateError(tr('{0}의 압축 파일 목록을 UTF-8로 읽을 수 없습니다.', name)) from exc


def listed_members(listing):
    expected = {}
    total = 0
    for block in re.split(r"\n\n+", listing.replace("\r\n", "\n").strip("\n")):
        fields = {}
        for line in block.split("\n"):
            field, sep, value = line.partition(" = ")
            if not sep or field in fields:
                raise UpdateError(tr("7-Zip의 압축 파일 목록을 확인할 수 없습니다."))
            fields[field] = value
        attributes = fields.get("Attributes", "").split()
        directory = fields.get("Folder") == "+" or any(value.startswith("D") or value.startswith("d") for value in attributes)
        if (fields.get("Encrypted") == "+" or any("link" in field.casefold() and value for field, value in fields.items())
                or any(value.startswith(("l", "p", "s", "c", "b")) or "L" in value for value in attributes)
                or fields.get("Alternate Stream") == "+"):
            raise UpdateError(tr("압축 파일에 연결 파일, 특수 파일 또는 암호화된 항목이 있습니다."))
        if "Path" not in fields or not fields.get("Size", "").isascii() or not fields["Size"].isdecimal():
            raise UpdateError(tr("7-Zip의 압축 파일 목록을 확인할 수 없습니다."))
        parts = member_path(fields["Path"].replace("\\", "/"))
        size = int(fields["Size"])
        total += size
        key = tuple(part.casefold() for part in parts)
        if key in expected or len(expected) >= 50000 or total > MAX_EXTRACTED:
            raise UpdateError(tr("압축 파일에 이름이 겹치는 항목이 있거나 압축 해제 한도를 초과합니다."))
        expected[key] = (size, directory)
    for key in expected:
        if any(parent in expected and not expected[parent][1] for parent in (key[:n] for n in range(1, len(key)))):
            raise UpdateError(tr("압축 파일에서 파일 이름과 폴더 이름이 겹칩니다."))
    return expected


def bandizip_members(listing):
    expected = {}
    for line in listing.split("\n"):
        name = line.removesuffix("\r").replace("\\", "/")
        if not name:
            continue
        directory = name.endswith("/")
        parts = member_path(name.removesuffix("/"))
        key = tuple(part.casefold() for part in parts)
        if key in expected or len(expected) >= 50000:
            raise UpdateError(tr("압축 파일에 이름이 겹치는 항목이 있거나 항목 수 한도를 초과합니다."))
        expected[key] = (None, True if directory else None)
    if not expected:
        raise UpdateError(tr("반디집의 압축 파일 목록을 읽을 수 없거나 비어 있습니다."))
    return expected


def verify_extracted_members(folder, expected):
    folder = io_path(folder)
    members = {}
    total = 0
    allowed_dirs = {key[:index] for key in expected for index in range(1, len(key))}
    for parent, dirs, files in folder.walk(follow_symlinks=False):
        for name in dirs + files:
            file = parent / name
            info = file.lstat()
            is_directory = stat.S_ISDIR(info.st_mode)
            reparse_point = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            if (is_link(file) or reparse_point or not (is_directory or stat.S_ISREG(info.st_mode))
                    or (not is_directory and info.st_nlink != 1)):
                raise UpdateError(tr("압축을 푼 파일에 연결 파일 또는 특수 파일이 있습니다."))
            parts = member_path(file.relative_to(folder).as_posix())
            key = tuple(part.casefold() for part in parts)
            size = 0 if is_directory else info.st_size
            total += size
            if len(members) >= 50000 or total > MAX_EXTRACTED:
                raise UpdateError(tr("압축 해제 크기 또는 항목 수 한도를 초과합니다."))
            listed = expected.get(key)
            matches = (listed[0] in (None, size) and listed[1] in (None, is_directory)
                       if listed is not None else is_directory and key in allowed_dirs)
            if key in members or not matches:
                raise UpdateError(tr("압축을 푼 파일이 압축 파일 목록과 일치하지 않습니다."))
            members[key] = (parts, ExtractedEntry(file, size, is_directory))
    if expected.keys() - members.keys():
        raise UpdateError(tr("압축을 푼 파일이 압축 파일 목록과 일치하지 않습니다."))
    return members


def extract_external_archive(path, kind, folder):
    executable = seven_zip_executable()
    if executable:
        expected = listed_members(seven_zip_run(executable, path, kind, "l"))
        seven_zip_run(executable, path, kind, "x", output=folder)
    else:
        executable = bandizip_executable()
        if not executable:
            raise UpdateError(tr("RAR과 7z를 열려면 7-Zip을 설치하거나 반디집(bz.exe)을 설치하세요."))
        # Pass a recognized extension to Bandizip even when the download had no filename.
        with tempfile.TemporaryDirectory(prefix="bandizip-", dir=path.parent) as scratch:
            named_path = Path(scratch) / ("mod.7z" if kind == "7z" else "mod.rar")
            path.rename(named_path)
            try:
                expected = bandizip_members(bandizip_run(executable, named_path, "l"))
                bandizip_run(executable, named_path, "x", output=folder)
            finally:
                named_path.rename(path)
    return verify_extracted_members(folder, expected)


def declared_load_folders(archive, members, prefix):
    manifest = members.get((*prefix, "loadfolders.xml"))
    if not manifest or manifest[1].is_dir():
        return set()
    with archive.open(manifest[1]) as file:
        data = file.read(MAX_XML + 1)
    if len(data) > MAX_XML or b"<!doctype" in data.replace(b"\x00", b"").lower():
        return set()
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return set()
    if root.tag != "loadFolders":
        return set()
    return {
        (*prefix, *item.text.strip().replace("\\", "/").strip("/").casefold().split("/"))
        for item in root.findall("./*/li") if item.text
    }


def archive_catalog(archive, members, *, source_repo="", archive_name=""):
    roots = {}
    for key, (_, entry) in members.items():
        if key[-2:] != ("about", "about.xml"):
            continue
        if entry.is_dir():
            roots[key[:-2]] = None
            continue
        try:
            with archive.open(entry) as file:
                roots[key[:-2]] = parse_about(file.read(MAX_XML + 1))
        except UpdateError:
            roots[key[:-2]] = None
    if not roots and source_repo:
        return infer_mod_roots(archive, members, source_repo, archive_name)
    # Some compatibility folders have their own About.xml but are loaded by the main mod.
    included = set()
    for prefix in sorted(roots, key=len):
        if prefix not in included and roots[prefix] is not None:
            included.update(declared_load_folders(archive, members, prefix))
    return {prefix: info for prefix, info in roots.items() if prefix not in included}


def infer_mod_roots(archive, members, source_repo, archive_name):
    load_parents = {}
    for key, (_, entry) in members.items():
        if key[-1] == "loadfolders.xml" and not entry.is_dir():
            prefix = key[:-1]
            for child in declared_load_folders(archive, members, prefix):
                if child[:len(prefix)] == prefix and all(safe_folder_name(part) for part in child):
                    load_parents[child] = prefix

    names = {}
    for key, (parts, entry) in members.items():
        if entry.is_dir() or not entry.file_size or any(part.startswith(".") or part == "__macosx" for part in key):
            continue
        suffix = Path(key[-1]).suffix
        for index, part in enumerate(key[:-1]):
            if suffix not in MOD_FILE_TYPES.get(part, ()):
                continue
            prefix = key[:index]
            root = load_parents.get(prefix, prefix)
            if root == prefix and prefix and (prefix[-1] == "common" or VERSION_FOLDER.fullmatch(prefix[-1])):
                root = prefix[:-1]
            name = parts[len(root) - 1] if root else Path(archive_name).stem or "RimWorld 모드"
            names.setdefault(root, name)
            break

    source_key = repository_key(source_repo)
    catalog = {}
    for prefix, name in names.items():
        # Include the root so two mods from the same post cannot share an ID.
        identity = "/".join(prefix) if prefix else name.casefold()
        digest = hashlib.sha256(f"{source_key}\0{identity}".encode()).hexdigest()[:24]
        package_id = f"rimworldupdater.local.{digest}"
        catalog[prefix] = ModInfo(package_id, name, frozenset(), generated_about=True)
    return catalog


def inspect_asset(asset, progress=None):
    with tempfile.TemporaryDirectory(prefix="RimWorldGitHubUpdater-") as scratch:
        path = Path(scratch) / "archive"
        download(asset, path, progress)
        return inspect_archive_contents(path)


def inspect_archive(path, *, source_repo=""):
    prepared = prepare_local_archive(path, source_repo=source_repo)
    try:
        return prepared.candidates
    finally:
        prepared.close()


def prepare_local_archive(path, *, source_repo, file_identity=""):
    with ExitStack() as resources:
        scratch = resources.enter_context(tempfile.TemporaryDirectory(prefix="RimWorldGitHubUpdater-"))
        snapshot = Path(scratch) / "archive"
        with io_path(path).open("rb") as source:
            digest = copy_archive(source, snapshot)
        # Distinguish archives with the same mod folder name and no About.xml.
        mod_identity = (f"{source_repo}\0{hashlib.sha256(file_identity.encode()).hexdigest()}"
                        if file_identity else source_repo)
        payloads = resources.enter_context(open_mod_payloads(
            snapshot, allow_embedded=path.suffix.casefold() in IMAGE_ARCHIVE_SUFFIXES,
            source_repo=mod_identity, archive_name=path.name, allow_nested=True,
        ))
        candidates = payload_candidates(payloads, mod_identity)
        return PreparedArchive(path, source_repo, snapshot, digest, payloads, candidates, resources.pop_all())


def inspect_archive_contents(path, *, allow_embedded=False, source_repo="", archive_name="", allow_nested=False):
    with open_mod_payloads(path, allow_embedded=allow_embedded, source_repo=source_repo,
                           archive_name=archive_name, allow_nested=allow_nested) as payloads:
        return payload_candidates(payloads, source_repo)


def payload_candidates(payloads, source_repo):
    candidates = tuple(info for _, _, catalog in payloads for info in catalog.values() if info is not None)
    if not candidates:
        if source_repo and not any(catalog for _, _, catalog in payloads):
            raise UpdateError(tr("About.xml이 없고 림월드 모드 폴더 구조도 찾지 못했습니다."))
        raise UpdateError(tr("압축 파일에 packageId를 읽을 수 있는 About.xml이 없습니다."))
    return candidates


def embedded_archive_header(path):
    overlap = max(map(len, EXTERNAL_ARCHIVE_TYPES)) - 1
    previous = b""
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(CHUNK), b""):
            data = previous + chunk
            header = EXTERNAL_ARCHIVE_SIGNATURE.search(data)
            if header:
                offset = source.tell() - len(data) + header.start()
                return EXTERNAL_ARCHIVE_TYPES[header.group()], offset
            previous = data[-overlap:]
    return None, 0


@contextmanager
def open_mod_archive(path, *, allow_embedded=False):
    with path.open("rb") as source:
        header = EXTERNAL_ARCHIVE_SIGNATURE.match(source.read(8))
    offset = 0
    if header:
        kind = EXTERNAL_ARCHIVE_TYPES[header.group()]
    else:
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            kind, offset = embedded_archive_header(path) if allow_embedded else (None, 0)
            if kind is None:
                raise UpdateError(tr("파일에서 유효한 ZIP, RAR 또는 7z 압축 데이터를 확인할 수 없습니다. "
                                  "이미지 확장자라면 실제 압축 파일이 들어 있는 원본을 선택하세요.")) from exc
        else:
            try:
                with archive:
                    yield archive, zip_members(archive)
            except zipfile.BadZipFile as exc:
                raise UpdateError(tr("ZIP 압축 파일이 손상되었습니다. 원본 파일을 다시 받아 주세요.")) from exc
            return

    with archive_workspace(path.parent, "unpack-") as folder:
        if offset:
            extracted_archive = folder / ("embedded.7z" if kind == "7z" else "embedded.rar")
            with path.open("rb") as source:
                source.seek(offset)
                copy_archive(source, extracted_archive)
            path = extracted_archive
            folder = folder / "contents"
            folder.mkdir()
        members = extract_external_archive(path, kind, folder)
        yield ExtractedArchive(), members


@contextmanager
def open_mod_payloads(path, *, allow_embedded, source_repo, archive_name, allow_nested):
    with open_mod_archive(path, allow_embedded=allow_embedded) as (archive, members):
        catalog = archive_catalog(archive, members, source_repo=source_repo, archive_name=archive_name)
        if catalog or not allow_nested:
            yield [(archive, members, catalog)]
            return

        payloads = []
        first_error = ""
        total_size = sum(entry.file_size for _, entry in members.values())
        total_members = len(members)
        with tempfile.TemporaryDirectory(prefix="nested-", dir=path.parent) as scratch, ExitStack() as accepted:
            for index, (parts, entry) in enumerate(members.values()):
                name = parts[-1]
                suffix = Path(name).suffix.casefold()
                if entry.is_dir() or suffix not in ARCHIVE_SUFFIXES:
                    continue
                nested_path = Path(scratch) / f"{index}{suffix}"
                with ExitStack() as attempt:
                    attempt.callback(nested_path.unlink, missing_ok=True)
                    try:
                        with archive.open(entry) as source:
                            copy_archive(source, nested_path)
                        inner, entries = attempt.enter_context(open_mod_archive(nested_path))
                    except (UpdateError, zipfile.BadZipFile, NotImplementedError) as error:
                        if not first_error:
                            first_error = tr('안쪽 압축 파일 {0}을 읽을 수 없습니다. {1}', name, error)
                        continue
                    total_size += sum(item.file_size for _, item in entries.values())
                    total_members += len(entries)
                    if total_size > MAX_EXTRACTED or total_members > MAX_ARCHIVE_MEMBERS:
                        raise UpdateError(tr("바깥 압축과 안쪽 압축의 합계가 압축 해제 한도를 초과합니다."))
                    inner_catalog = archive_catalog(inner, entries, source_repo=source_repo, archive_name=name)
                    if inner_catalog:
                        accepted.enter_context(attempt.pop_all())
                        payloads.append((inner, entries, inner_catalog))
            if not payloads and first_error:
                raise UpdateError(tr('림월드 모드 폴더 구조를 찾지 못했습니다. {0}', first_error))
            yield payloads


def select_mod(catalog, root, expected_package_id=None):
    candidates = [(prefix, info) for prefix, info in catalog.items()
                  if info is not None and (not expected_package_id or info.package_id == expected_package_id)]
    if expected_package_id and not candidates:
        raise PackageMismatch(tr('압축 파일에 등록된 packageId가 없습니다. {0}', expected_package_id))
    packages = {info.package_id for _, info in candidates}
    installed = {}
    for folder, info in find_mods(root):
        if info.package_id in packages:
            installed.setdefault(info.package_id, []).append((folder, info))
    matches = [(prefix, folder, current, info) for prefix, info in candidates
               for folder, current in installed.get(info.package_id, ())]
    if not matches:
        raise UpdateError(tr("압축 파일의 About.xml과 packageId가 일치하는 설치본을 찾지 못했습니다. Mods 폴더와 압축 파일을 확인하세요."))
    if len(matches) > 1:
        raise UpdateError(tr("같은 압축 파일에 대응하는 설치본이 여러 개입니다. 해당 모드 전용 ZIP을 고르거나 중복 설치본을 정리하세요."))
    prefix, folder, current, incoming = matches[0]
    check_mod_root(prefix, catalog)
    return prefix, folder, current, incoming


def select_new_mod(catalog, package_id):
    matches = [(prefix, info) for prefix, info in catalog.items() if info and info.package_id == package_id]
    if not matches:
        raise PackageMismatch(tr('압축 파일에 등록된 packageId가 없습니다. {0}', package_id))
    if len(matches) > 1:
        raise UpdateError(tr("압축 파일에 같은 packageId를 사용하는 모드가 여러 개 있습니다. 설치할 모드 전용 압축 파일을 선택하세요."))
    prefix, incoming = matches[0]
    check_mod_root(prefix, catalog)
    return prefix, incoming


def check_mod_root(prefix, catalog):
    if any(other[:len(prefix)] == prefix and other != prefix for other in catalog):
        raise UpdateError(tr("대상 폴더 안에 다른 모드가 포함되어 있습니다. 해당 모드 전용 압축 파일을 선택하세요."))


def unpack_mod(archive, members, prefix, stage, incoming, current=None, folder=None):
    payload = [(parts[len(prefix):], entry) for key, (parts, entry) in members.items()
               if key[:len(prefix)] == prefix and len(key) > len(prefix)]
    files = [tuple(part.casefold() for part in parts) for parts, entry in payload if not entry.is_dir()]
    if not any(CONTENT_FOLDERS.intersection(parts[:-1]) for parts in files):
        raise UpdateError(tr("압축 파일에 림월드에서 읽을 모드 파일이 없습니다."))
    if current is not None:
        folder = io_path(folder)
        incoming_has_dll = any("assemblies" in parts[:-1] and parts[-1].endswith(".dll") for parts in files)
        installed_has_dll = any(
            "assemblies" in {part.casefold() for part in path.relative_to(folder).parts[:-1]}
            for path in folder.rglob("*") if path.suffix.casefold() == ".dll"
        )
        if installed_has_dll and not incoming_has_dll:
            raise UpdateError(tr("기존 모드의 Assemblies DLL이 압축 파일에 없습니다. 빌드된 배포 파일을 선택하세요."))
        if "1.7" in current.versions and incoming.versions and "1.7" not in incoming.versions:
            raise UpdateError(tr("선택한 압축 파일의 About.xml에는 RimWorld 1.7 지원이 표시되어 있지 않습니다."))
    require_space(stage.parent, 2 * sum(item.file_size for _, item in payload) + 2 * CHUNK)
    stage.mkdir()
    longest = len(MARKER)
    for parts, entry in payload:
        if current is None:
            longest = max(longest, windows_units("\\".join(parts)))
        if incoming.generated_about and parts[0].casefold() == "about":
            parts = ("About", *parts[1:])
        output = stage.joinpath(*parts)
        if entry.is_dir():
            output.mkdir(parents=True, exist_ok=True)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target, CHUNK)
    if incoming.generated_about:
        metadata = ET.Element("ModMetaData")
        ET.SubElement(metadata, "name").text = incoming.name
        ET.SubElement(metadata, "author").text = "Unknown"
        ET.SubElement(metadata, "packageId").text = incoming.package_id
        ET.SubElement(metadata, "description").text = tr("림월드 모드 업데이터가 생성한 About.xml입니다.")
        about = stage / "About"
        about.mkdir(exist_ok=True)
        with (about / "About.xml").open("xb") as file:
            ET.ElementTree(metadata).write(file, encoding="utf-8", xml_declaration=True)
    if installed_info(stage).package_id != incoming.package_id:
        raise UpdateError(tr("압축을 푼 모드의 packageId를 다시 확인할 수 없습니다."))
    return longest


def ensure_game_closed():
    if os.name != "nt":
        return
    tasklist = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"
    result = subprocess.run([str(tasklist), "/FO", "CSV", "/NH"], capture_output=True,
                            timeout=10, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    if re.search(rb'^"(rimworldwin64|rimworldwin|rimworld)\.exe",', result.stdout, re.I | re.M):
        raise UpdateError(tr("설치, 업데이트 또는 복원을 진행하려면 RimWorld를 종료하세요."))


@contextmanager
def copy_for_install(source, root, package_id):
    source = io_path(source)
    incoming = installed_info(source)
    if incoming.package_id != package_id:
        raise UpdateError(tr("복사할 모드의 packageId가 일치하지 않습니다."))
    # Create the copy as a direct child of Mods. A rename from the extraction directory would retain its ACL.
    staged = io_path(root / f"{INSTALL_COPY_PREFIX}{uuid4().hex}")
    try:
        staged.mkdir()
    except PermissionError as exc:
        raise UpdateError(tr("Mods 폴더에 모드 파일을 쓸 권한이 없습니다. {0}", root)) from exc

    def skip_about(folder, names):
        return [name for name in names if name.casefold() == "about"] if Path(folder) == source else []

    try:
        # Copy About last so a directory with incomplete mod files cannot be discovered as an install.
        shutil.copytree(source, staged, ignore=skip_about, dirs_exist_ok=True)
        shutil.copytree(source / "About", staged / "About")
        if installed_info(staged) != incoming:
            raise UpdateError(tr("복사한 모드의 정보가 원본과 일치하지 않습니다."))
        yield staged
    finally:
        if os.path.lexists(staged):
            shutil.rmtree(staged, onexc=retry_readonly_delete)


@contextmanager
def update_lock(store):
    lock = store / ".lock"
    if is_link(lock):
        raise UpdateError(tr("백업 폴더의 잠금 파일이 연결 파일입니다."))
    with lock.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise UpdateError(tr("이 Mods 폴더에서 다른 업데이트가 진행 중입니다.")) from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise UpdateError(tr("이 Mods 폴더에서 다른 업데이트가 진행 중입니다.")) from exc
        yield


def safe_folder_name(name):
    return (isinstance(name, str) and bool(name) and not name.endswith((".", " "))
            and not INVALID_FOLDER_CHARS.search(name)
            and not RESERVED_NAME.fullmatch(name.split(".", 1)[0].rstrip(" ")))


def windows_desktop_sid(folder):
    import ctypes as ct
    from ctypes import wintypes as win

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.GetVolumePathNameW.argtypes = [win.LPCWSTR, win.LPWSTR, win.DWORD]
    kernel.GetVolumeInformationW.argtypes = [win.LPCWSTR, win.LPWSTR, win.DWORD, ct.POINTER(win.DWORD),
                                              ct.POINTER(win.DWORD), ct.POINTER(win.DWORD), win.LPWSTR, win.DWORD]
    volume_root = ct.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(folder), volume_root, len(volume_root)):
        raise ct.WinError(ct.get_last_error())
    flags = win.DWORD()
    if not kernel.GetVolumeInformationW(volume_root, None, 0, None, None, ct.byref(flags), None, 0):
        raise ct.WinError(ct.get_last_error())
    if not flags.value & 0x00000008:  # FILE_PERSISTENT_ACLS
        return None

    # Resolve the desktop account even when the updater was started with a different administrator account.
    user = ct.WinDLL("user32", use_last_error=True)
    security = ct.WinDLL("advapi32", use_last_error=True)
    user.GetShellWindow.restype = win.HWND
    user.GetWindowThreadProcessId.argtypes = [win.HWND, ct.POINTER(win.DWORD)]
    kernel.OpenProcess.argtypes = [win.DWORD, win.BOOL, win.DWORD]
    kernel.OpenProcess.restype = win.HANDLE
    kernel.CloseHandle.argtypes = [win.HANDLE]
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    security.OpenProcessToken.argtypes = [win.HANDLE, win.DWORD, ct.POINTER(win.HANDLE)]
    security.GetTokenInformation.argtypes = [win.HANDLE, ct.c_int, ct.c_void_p, win.DWORD, ct.POINTER(win.DWORD)]
    security.ConvertSidToStringSidW.argtypes = [ct.c_void_p, ct.POINTER(win.LPWSTR)]

    pid = win.DWORD(os.getpid())
    desktop = user.GetShellWindow()
    if desktop and not user.GetWindowThreadProcessId(desktop, ct.byref(pid)):
        raise ct.WinError(ct.get_last_error())
    process = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        raise ct.WinError(ct.get_last_error())
    token = win.HANDLE()
    try:
        if not security.OpenProcessToken(process, 0x0008, ct.byref(token)):  # TOKEN_QUERY
            raise ct.WinError(ct.get_last_error())
        size = win.DWORD()
        security.GetTokenInformation(token, 1, None, 0, ct.byref(size))  # TokenUser
        if not size.value:
            raise ct.WinError(ct.get_last_error())
        info = ct.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 1, info, size.value, ct.byref(size)):
            raise ct.WinError(ct.get_last_error())
        text = win.LPWSTR()
        user_sid = ct.c_void_p.from_buffer(info)  # TOKEN_USER starts with the SID pointer.
        if not security.ConvertSidToStringSidW(user_sid, ct.byref(text)):
            raise ct.WinError(ct.get_last_error())
        try:
            return text.value
        finally:
            kernel.LocalFree(ct.cast(text, ct.c_void_p))
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(process)


def check_permission_target(folder):
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or is_link(folder)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise UpdateError(tr("연결된 모드 폴더의 권한은 변경할 수 없습니다."))


def grant_mod_read_access(folder, sid):
    check_permission_target(folder)
    icacls = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe"
    # Preserve existing ACEs. The explicit grant is inherited by ordinary child folders and files.
    result = subprocess.run([str(icacls), str(folder), "/grant", f"*{sid}:(OI)(CI)RX", "/L", "/Q"],
                            capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                            encoding="oem", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or str(result.returncode)
        raise UpdateError(tr("폴더에 읽기·실행 권한을 추가하지 못했습니다. {0}", detail))


def repairable_mod_folders(root):
    with os.scandir(root) as entries:
        names = [entry.name for entry in entries if safe_folder_name(entry.name)
                 and not INSTALL_COPY_NAME.fullmatch(entry.name)
                 and entry.is_dir(follow_symlinks=False)]
    return sorted(names, key=str.casefold)


def repair_mod_permissions(value, names, progress):
    root = mods_root(value)
    ensure_game_closed()
    sid = windows_desktop_sid(root)
    if sid is None:
        raise UpdateError(tr("이 드라이브는 Windows 폴더 권한을 지원하지 않습니다."))
    store = root.parent / BACKUPS
    if is_link(store):
        raise UpdateError(tr("백업 폴더가 연결된 폴더입니다."))
    store.mkdir(exist_ok=True)
    repaired, issues = 0, []
    with update_lock(store):
        allowed = set(repairable_mod_folders(root))
        for name in dict.fromkeys(names):
            progress(tr("모드 폴더 권한을 복구하는 중… {0}", name))
            try:
                if name not in allowed:
                    raise UpdateError(tr("현재 Mods 폴더 안의 모드를 다시 선택하세요."))
                folder = root / name
                check_permission_target(folder)
                installed_info(folder)
                validate_mod_tree(folder, changing_permissions=True)
                grant_mod_read_access(folder, sid)
            except (OSError, UpdateError, subprocess.SubprocessError) as exc:
                issues.append(f"{name}\n{exc}")
            else:
                repaired += 1
    return repaired, issues


def is_backup_name(name):
    return name.startswith("update-") or bool(BACKUP_NAME.fullmatch(name))


def backup_directories(store):
    return (directory for directory in store.glob("*") if is_backup_name(directory.name))


def pending_backups(store):
    for directory in backup_directories(store):
        if not is_link(directory):
            pending = directory / "pending.json"
            if not is_link(pending) and pending.is_file():
                yield pending


def recover_pending(store, root):
    for pending in sorted(pending_backups(store)):
        data = json.loads(pending.read_text(encoding="utf-8"))
        name = data["folder"]
        if not safe_folder_name(name):
            raise UpdateError(tr('이전 업데이트의 백업 기록을 확인하세요. {0}', pending.parent))
        target = root / name
        previous = pending.parent / "previous"
        if not os.path.lexists(target):
            if not previous.is_dir() or installed_info(previous).package_id != data.get("packageId"):
                raise UpdateError(tr('이전 업데이트를 자동 복구할 수 없습니다. {0}', pending.parent))
            previous.rename(target)
        if previous.is_dir() and not is_link(previous):
            pending.replace(pending.with_name("backup.json"))
        else:
            pending.unlink()


def recover_updates(root):
    store = root.parent / BACKUPS
    if is_link(store) or not store.is_dir() or not next(pending_backups(store), None):
        return
    ensure_game_closed()
    with update_lock(store):
        recover_pending(store, root)


def create_backup_directory(store, saved_at, info):
    name = INVALID_FOLDER_CHARS.sub("_", info.name or info.package_id)
    name = name.encode("utf-8")[:120].decode("utf-8", errors="ignore").strip(" .") or "RimWorld 모드"
    base = f"{saved_at:{BACKUP_TIMESTAMP}} - {name}"
    backup = store / base
    number = 2
    while True:
        try:
            backup.mkdir()
            return backup
        except FileExistsError:
            backup = store / f"{base} ({number})"
            number += 1


def replace_mod(source, target, info, store):
    with copy_for_install(source, target.parent, info.package_id) as stage:
        return swap_mod(stage, target, info, store)


def swap_mod(stage, target, info, store):
    ensure_game_closed()
    installed = installed_info(target)
    if installed.package_id != info.package_id:
        raise UpdateError(tr("업데이트 중 설치된 모드가 변경되었습니다."))
    saved_at = datetime.now().astimezone()
    backup = create_backup_directory(store, saved_at, installed)
    previous = backup / "previous"
    pending = backup / "pending.json"
    journal = backup / "pending.tmp"
    with journal.open("x", encoding="utf-8") as file:
        json.dump({"folder": target.name, "packageId": info.package_id, "saved_at": saved_at.isoformat()},
                  file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    journal.rename(pending)
    target.rename(previous)
    try:
        stage.rename(target)
    except OSError as exc:
        try:
            previous.rename(target)
        except OSError as rollback:
            raise UpdateError(tr('모드 교체와 즉시 복구에 실패했습니다. 원본 백업: {0}\n{1}', previous, rollback)) from exc
        try:
            pending.unlink()
            backup.rmdir()
        except OSError:
            pass
        raise UpdateError(tr('교체에 실패하여 원본을 복구했습니다. {0}', exc)) from exc
    try:
        pending.rename(backup / "backup.json")
    except OSError:
        pass  # A later run sees the installed directory and retains the backup.
    return previous


def install_folder_name(root, stem, preferred, occupied, longest):
    # Keep the final path usable in non-long-path-aware readers when possible.
    # Count both separators and leave room for the terminating NUL.
    limit = 259 - windows_units(str(root)) - 2 - longest if longest else 255
    if limit < 1:
        limit = 255  # Even a one-character name cannot help. Preserve the payload.
    if (safe_folder_name(preferred) and not INSTALL_COPY_NAME.fullmatch(preferred)
            and preferred.casefold() not in occupied and windows_units(preferred) <= limit):
        return preferred
    # stem is sanitized ASCII, so slices cannot split a UTF-16 surrogate pair.
    number = 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        if len(suffix) >= limit:
            name = str(number)
        else:
            name = stem[:limit - len(suffix)].rstrip(".") + suffix
        if not safe_folder_name(name) or INSTALL_COPY_NAME.fullmatch(name):
            name = "m" + name[1:]
        if name.casefold() not in occupied:
            return name
        number += 1


def install_mod(source, root, info, original_folder="", *, longest=0):
    stem = re.sub(r"[^a-z0-9._-]+", "-", info.package_id).strip("._-")[:100].rstrip(".") or "RimWorld-mod"
    if not safe_folder_name(stem):
        stem = f"mod-{stem}"
    occupied = {folder.name.casefold() for folder in root.iterdir()}
    name = install_folder_name(root, stem, original_folder, occupied, longest)
    target = root / name
    with copy_for_install(source, root, info.package_id) as stage:
        ensure_game_closed()
        if any(installed.package_id == info.package_id for _, installed in find_mods(root)):
            raise UpdateError(tr("같은 packageId의 모드가 이미 설치되었습니다. 목록을 다시 읽은 뒤 업데이트를 선택하세요."))
        if os.path.lexists(target):
            raise UpdateError(tr("설치할 폴더가 이미 생성되었습니다. 목록을 다시 읽고 다시 시도하세요."))
        stage.rename(target)


def read_backup(directory):
    if is_link(directory) or os.path.lexists(directory / "pending.json"):
        raise UpdateError(tr("아직 처리가 끝나지 않았거나 연결된 백업입니다."))
    previous = directory / "previous"
    info = installed_info(previous)
    manifest = directory / "backup.json"
    original_folder = ""
    new_timestamp = BACKUP_NAME.fullmatch(directory.name)
    old_timestamp = re.match(r"update-(\d{8}-\d{6})-", directory.name)
    if new_timestamp:
        saved_at = datetime.strptime(new_timestamp[1], BACKUP_TIMESTAMP).astimezone()
    elif old_timestamp:
        saved_at = datetime.strptime(old_timestamp[1], "%Y%m%d-%H%M%S").astimezone()
    else:
        saved_at = datetime.fromtimestamp(directory.stat().st_mtime).astimezone()
    if os.path.lexists(manifest):
        if is_link(manifest) or not manifest.is_file() or manifest.stat().st_size > MAX_XML:
            raise UpdateError(tr("백업 정보를 읽을 수 없습니다."))
        recorded = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(recorded, dict) or recorded.get("packageId") != info.package_id:
            raise UpdateError(tr("백업 정보와 모드의 packageId가 일치하지 않습니다."))
        if safe_folder_name(recorded.get("folder")):
            original_folder = recorded["folder"]
        if isinstance(recorded.get("saved_at"), str):
            saved_at = datetime.fromisoformat(recorded["saved_at"]).astimezone()
    marker = load_marker(previous)
    version = marker.get("asset" if str(marker.get("key", "")).startswith("zip:") else "label")
    return ModBackup(directory, info, saved_at, original_folder, version if isinstance(version, str) else "")


def list_backups(value):
    root = mods_root(value)
    store = root.parent / BACKUPS
    if is_link(store):
        raise UpdateError(tr("백업 폴더가 연결된 폴더입니다."))
    backups = []
    for directory in backup_directories(store):
        try:
            backups.append(read_backup(directory))
        except (OSError, ValueError, UpdateError):
            continue
    return sorted(backups, key=lambda item: item.saved_at, reverse=True)


def validate_mod_tree(directory, *, changing_permissions=False):
    directory = io_path(directory)

    def raise_walk_error(error):
        raise error

    for parent, dirs, files in directory.walk(on_error=raise_walk_error if changing_permissions else None,
                                              follow_symlinks=False):
        for name in dirs + files:
            path = parent / name
            info = path.lstat()
            if is_link(path) or stat.S_IFMT(info.st_mode) not in {stat.S_IFDIR, stat.S_IFREG}:
                raise UpdateError(tr("모드 폴더 안에 연결 파일이나 특수 파일이 있습니다."))
            if changing_permissions and (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                                        or stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
                raise UpdateError(tr("모드 폴더 안에 연결 파일이나 특수 파일이 있습니다."))


def restore_backup(value, selected, progress=lambda stage: None):
    root = mods_root(value)
    ensure_game_closed()
    store = root.parent / BACKUPS
    if selected.directory.parent != store or is_link(store) or not is_backup_name(selected.directory.name):
        raise UpdateError(tr("선택한 Mods 폴더의 백업을 다시 선택하세요."))
    with update_lock(store):
        recover_pending(store, root)
        backup = read_backup(selected.directory)
        if backup.info != selected.info or backup.saved_at != selected.saved_at:
            raise UpdateError(tr("백업 정보가 바뀌었습니다. 목록을 다시 열어 선택하세요."))
        current = [(folder, info) for folder, info in find_mods(root) if info.package_id == backup.info.package_id]
        if len(current) > 1:
            raise UpdateError(tr("같은 packageId의 설치본이 여러 개 있습니다. 중복 설치본을 정리한 뒤 복원하세요."))
        previous = backup.directory / "previous"
        progress(tr("복원할 백업을 확인하고 복사하는 중…"))
        validate_mod_tree(previous)
        if current:
            progress(tr("현재 설치본을 백업하고 선택한 버전으로 교체하는 중…"))
            folder, info = current[0]
            return backup.info.name, replace_mod(previous, folder, info, store)
        progress(tr("선택한 백업을 로컬 Mods 폴더로 불러오는 중…"))
        install_mod(previous, root, backup.info, original_folder=backup.original_folder)
        return backup.info.name, None


def delete_tree(target, store):
    detached = Path(tempfile.mkdtemp(prefix="delete-", dir=store))
    moved = detached / "files"
    try:
        target.rename(moved)
    except OSError:
        detached.rmdir()
        raise
    try:
        shutil.rmtree(io_path(detached), onexc=retry_readonly_delete)
    except OSError as exc:
        raise UpdateError(tr('목록에서 제거했지만 일부 파일을 지우지 못했습니다. 남은 파일: {0}\n{1}', detached, exc)) from exc


def retry_readonly_delete(action, path, error):
    file = Path(path)
    if os.name != "nt" or action is not os.unlink or not isinstance(error, PermissionError) or is_link(file):
        raise error
    file.chmod(stat.S_IWRITE)
    action(path)


def delete_backup(value, selected):
    root = mods_root(value)
    store = root.parent / BACKUPS
    if selected.directory.parent != store or is_link(store) or not is_backup_name(selected.directory.name):
        raise UpdateError(tr("선택한 Mods 폴더의 백업을 다시 선택하세요."))
    with update_lock(store):
        if read_backup(selected.directory) != selected:
            raise UpdateError(tr("백업 정보가 바뀌었습니다. 목록을 다시 열어 선택하세요."))
        delete_tree(selected.directory, store)


def delete_installed(value, folder, package_id):
    root = mods_root(value)
    if folder.parent != root or not safe_folder_name(folder.name) or not package_id:
        raise UpdateError(tr("삭제할 로컬 모드를 다시 선택하세요."))
    ensure_game_closed()
    store = root.parent / BACKUPS
    if is_link(store):
        raise UpdateError(tr("백업 폴더가 연결된 폴더입니다."))
    store.mkdir(exist_ok=True)
    with update_lock(store):
        recover_pending(store, root)
        if installed_info(folder).package_id != package_id:
            raise UpdateError(tr("설치본의 packageId가 바뀌었습니다. 목록을 다시 읽어 주세요."))
        delete_tree(folder, store)


FILE_LIST = ".rimworld-file-list.json"


def tree_files(folder):
    folder = io_path(folder)
    def fail(exc):
        raise exc
    if is_link(folder):
        raise UpdateError(tx("연결된 폴더입니다.", "Linked folder."))
    for base, dirs, files in os.walk(folder, onerror=fail):
        for name in dirs + files:
            path = Path(base) / name
            if is_link(path):
                raise UpdateError(tx("연결 파일이 있습니다.", "Linked file detected."))
        for name in files:
            path = Path(base) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise UpdateError(tx("일반 파일이 아닙니다.", "Unexpected special file."))
            yield path, path.relative_to(folder).as_posix()


def hashes(folder):
    result = {}
    for path, name in tree_files(folder):
        if name.casefold() not in (FILE_LIST, MARKER):
            with path.open("rb") as stream:
                result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def changes(before, after):
    return (sorted(before.keys() - after.keys()),
            sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
            sorted(after.keys() - before.keys()))


def integrity(folder):
    file = io_path(folder) / FILE_LIST
    if is_link(file) or not file.is_file() or file.stat().st_size > 64 * CHUNK:
        return None
    saved = json.loads(file.read_bytes())
    if not isinstance(saved, dict) or not saved or not all(isinstance(v, str) for v in saved.values()):
        return None
    return changes(saved, hashes(folder))


def save_record(folder, name, data):
    path = io_path(folder)
    target = path / name
    if is_link(target):
        raise UpdateError(tx("연결된 기록 파일입니다.","Linked record file."))
    tmp = path / (".tmp-" + uuid4().hex)
    try:
        with tmp.open("x", encoding="utf-8") as out:
            json.dump(data,out,ensure_ascii=False,separators=(",",":"))
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def update(value, remote, asset, progress=lambda stage: None, *, expected_package_id=None,
           local_zip=None, install_new=False, archive_applied=None, prepared=None, force=False, preview=False, relink=False, snapshot=None):
    if preview and install_new:
        raise UpdateError(tx("비교할 설치본이 없습니다.", "No installed copy to compare."))
    if (local_zip is not None or install_new) and not expected_package_id:
        raise UpdateError(tr("압축 파일을 적용하기 전에 대상 모드를 연결하세요."))
    if prepared is not None and (prepared.source != local_zip or prepared.source_repo != remote.repo):
        raise UpdateError(tr("검사한 압축 파일 또는 연결된 모드 주소가 달라졌습니다."))
    root = mods_root(value)
    ensure_game_closed()
    store = root.parent / BACKUPS
    if is_link(store):
        raise UpdateError(tr("백업 폴더가 연결된 폴더입니다."))
    store.mkdir(exist_ok=True)
    with update_lock(store):
        recover_pending(store, root)
        with archive_workspace(store, "download-") as work:
            archive_path = work / "archive"
            if local_zip is None:
                if snapshot is not None and snapshot and not preview:
                    handle, digest = snapshot[0]
                    with handle:
                        handle.seek(0)
                        if copy_archive(handle, archive_path) != digest:
                            raise UpdateError(tx("비교한 원본이 변경되었습니다.", "Preview archive changed."))
                else:
                    progress(tr('{0}에서 압축 파일을 내려받는 중…', asset.source_host))
                    download(asset, archive_path, progress)
                release_date = remote.date
            else:
                if prepared is None:
                    progress(tr("선택한 압축 파일을 읽는 중…"))
                    with io_path(local_zip).open("rb") as source:
                        digest = copy_archive(source, archive_path)
                else:
                    archive_path, digest = prepared.path, prepared.digest
                asset = Asset(local_zip.name, "", f"zip:{digest}")
                release_date = ""
            progress(tr("등록된 모드와 압축 파일의 packageId를 확인하는 중…" if remote.repo
                        else "압축 파일의 packageId를 확인하는 중…"))
            allow_embedded = local_zip is not None and local_zip.suffix.casefold() in IMAGE_ARCHIVE_SUFFIXES
            payload_context = (nullcontext(prepared.payloads) if prepared is not None else
                               open_mod_payloads(archive_path, allow_embedded=allow_embedded,
                                                 allow_nested=local_zip is not None,
                                                 source_repo=remote.repo if local_zip else "",
                                                 archive_name=local_zip.name if local_zip else ""))
            with payload_context as payloads:
                catalog = {(index, *prefix): info for index, (_, _, mods) in enumerate(payloads)
                           for prefix, info in mods.items()}
                if install_new:
                    prefix, incoming = select_new_mod(catalog, expected_package_id)
                    folder = current = None
                else:
                    prefix, folder, current, incoming = select_mod(catalog, root, expected_package_id)
                    marker = load_marker(folder)
                    saved_repo = marker.get("repo")
                    same_repo = isinstance(saved_repo, str) and repository_key(saved_repo) == repository_key(remote.repo)
                    generated_install = marker.get("generated_about") is True
                    if generated_install != incoming.generated_about or (incoming.generated_about and not same_repo):
                        raise PackageMismatch(tr("자동 생성된 About.xml을 쓰는 모드는 같은 출처의 설치본만 교체할 수 있습니다."))
                    if not (force or preview) and same_repo and marker.get("key") == asset.key:
                        if local_zip is not None and archive_applied is not None:
                            archive_applied(archive_path, asset.name, digest)
                        return incoming.name, None
                stage = io_path(work / "mod")
                archive, members, _ = payloads[prefix[0]]
                longest = unpack_mod(archive, members, prefix[1:], stage, incoming, current, folder)
            contents = hashes(stage)
            if preview:
                diff = changes(hashes(folder), contents)
                if snapshot is not None and local_zip is None:
                    # Retain the exact compared bytes until the user decides, without another network request.
                    temp = tempfile.TemporaryFile(dir=store)
                    try:
                        with archive_path.open("rb") as stream:
                            shutil.copyfileobj(stream,temp,CHUNK)
                        temp.seek(0)
                        snapshot.append((temp,hashlib.file_digest(temp,"sha256").hexdigest()))
                    except BaseException:
                        temp.close()
                        raise
                if relink and same_repo and local_zip is None and not any(diff):
                    progress(tx("파일 일치 · 버전 연결 중…","Matched files · linking version…"))
                    save_record(folder,FILE_LIST,contents)
                    save_record(folder,MARKER,dict(marker,key=asset.key,repo=remote.repo,label=remote.label,
                                                  date=remote.date,asset=asset.name))
                return diff
            with (stage / FILE_LIST).open("x", encoding="utf-8") as stream:
                json.dump(contents, stream, ensure_ascii=False, separators=(",", ":"))
            with (stage / MARKER).open("x", encoding="utf-8") as file:
                marker = {"repo": remote.repo, "key": asset.key, "label": remote.label,
                          "date": release_date, "asset": asset.name,
                          "downloaded_at": datetime.now(timezone.utc).isoformat()}
                if incoming.generated_about:
                    marker["generated_about"] = True
                json.dump(marker, file, ensure_ascii=False)
            if install_new:
                progress(tr("로컬 Mods 폴더에 새 모드를 설치하는 중…"))
                install_mod(stage, root, incoming, original_folder=incoming.name if incoming.generated_about else "",
                            longest=longest)
                backup = None
            else:
                progress(tr("기존 모드를 백업하고 새 파일로 교체하는 중…"))
                backup = replace_mod(stage, folder, current, store)
            if local_zip is not None and archive_applied is not None:
                archive_applied(archive_path, asset.name, digest)
            return incoming.name, backup


def install_local_archives(value, paths, progress):
    root = mods_root(value)
    ensure_game_closed()
    recover_updates(root)
    present = {info.package_id for _, info in find_mods(root)}
    installed = skipped = failed = 0
    issues = []
    remote = Remote("", "", "", ())

    for path in paths:
        progress(tr("압축파일을 확인하는 중… {0}", path.name))
        try:
            if path.suffix.casefold() not in ARCHIVE_SUFFIXES:
                raise UpdateError(tr("ZIP, RAR 또는 7Z 압축파일을 선택하세요."))
            prepared = prepare_local_archive(path, source_repo="", file_identity=f"local:{path.name.casefold()}")
        except Exception as error:
            failed += 1
            issues.append(f"{path.name}\n{error or type(error).__name__}")
            continue

        try:
            candidates = {info.package_id: info for info in prepared.candidates}
            for package_id, info in candidates.items():
                label = f"{path.name} · {info.name} ({package_id})"
                if package_id in present:
                    skipped += 1
                    issues.append(f"{label}\n{tr('같은 packageId의 모드가 이미 설치되어 있습니다.')}")
                    continue
                try:
                    update(str(root), remote, None, progress, expected_package_id=package_id,
                           local_zip=path, install_new=True, prepared=prepared)
                except Exception as error:
                    failed += 1
                    issues.append(f"{label}\n{error or type(error).__name__}")
                else:
                    present.add(package_id)
                    installed += 1
        finally:
            prepared.close()

    return installed, skipped, failed, issues


def guess_mods_dirs():
    steam_roots = []
    if os.name == "nt":
        import winreg
        for hive, key, value in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Valve\Steam", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    steam_roots.append(Path(winreg.QueryValueEx(handle, value)[0]))
            except OSError:
                continue
        program_files = os.environ.get("ProgramFiles(x86)")
        if program_files:
            steam_roots.append(Path(program_files) / "Steam")
    seen = set()
    for steam in steam_roots:
        libraries = [steam]
        try:
            content = (steam / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8-sig")
            paths = re.findall(r'"path"\s*"([^"]+)"', content, flags=re.I)
            libraries.extend(Path(path.replace("\\\\", "\\")) for path in paths)
        except (OSError, UnicodeError):
            pass
        for library in libraries:
            path = library / "steamapps" / "common" / "RimWorld" / "Mods"
            try:
                root = mods_root(str(path))
            except (UpdateError, OSError):
                continue
            if root not in seen:
                seen.add(root)
                yield root
