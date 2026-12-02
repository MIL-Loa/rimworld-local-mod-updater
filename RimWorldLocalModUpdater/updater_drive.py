"""Download Drive archives using a share link or the user's browser session."""
import subprocess
import tempfile
import urllib.error
import urllib.parse
from contextlib import suppress
from pathlib import Path

from websocket import WebSocketException

from updater_core import DRIVE_HOST, UpdateError, copy_archive, drive_page, request, safe_folder_name, update_lock
from updater_loverslab_browser import (
    BrowserInteractionRequired, account_browser, account_folder, installed_browser, receive_archive,
)
from updater_i18n import tr

DRIVE_DOWNLOAD_HOSTS = {DRIVE_HOST, "drive.usercontent.google.com"}


def download_location(value):
    repo, page = drive_page(value)
    file_id = repo.rsplit("/", 1)[1]
    resource = urllib.parse.urlsplit(page).query
    query = urllib.parse.urlencode({"export": "download", "id": file_id})
    suffix = f"&{resource}" if resource else ""
    return f"https://{DRIVE_HOST}/uc?{query}{suffix}", file_id


def guest_archive(url, folder, progress):
    try:
        response = request(url, "*/*", DRIVE_DOWNLOAD_HOSTS)
    except (urllib.error.URLError, UpdateError) as error:
        raise BrowserInteractionRequired(tr("공개 다운로드를 받을 수 없습니다. 로그인, 공유 권한 또는 사이트 확인이 필요할 수 있습니다.")) from error
    with response:
        content_type = response.headers.get_content_type()
        if content_type.startswith("text/") or content_type in {"application/json", "application/xml"}:
            raise BrowserInteractionRequired(tr("구글 드라이브가 파일 대신 확인 페이지를 열었습니다."))
        name = response.headers.get_filename() or ""
        if not safe_folder_name(name) or len(name.encode("utf-16-le", errors="replace")) > 200:
            name = "GoogleDrive.zip"
        archive = folder / name
        copy_archive(response, archive, progress=progress)
    return archive


def download_drive(value, progress, *, visible=False, signed_in=False):
    url, file_id = download_location(value)
    base = account_folder("GoogleDrive")
    downloads = base / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    with update_lock(base), tempfile.TemporaryDirectory(prefix="Download-", dir=downloads) as scratch:
        folder = Path(scratch)
        archive = None
        if not visible and not signed_in:
            progress(tr("공개 구글 드라이브 파일을 내려받는 중…"))
            try:
                archive = guest_archive(url, folder, progress)
            except BrowserInteractionRequired as error:
                try:
                    name, _ = installed_browser()
                except UpdateError:
                    raise error from None
                if not (base / name / "Default").is_dir():
                    raise
        if archive is None:
            name, executable = installed_browser()
            try:
                with account_browser(executable, base / name, visible=visible) as browser:
                    progress(tr("전용 브라우저에서 다운로드를 확인하세요.") if visible else
                             tr("저장된 Google 로그인으로 다운로드하는 중…"))
                    archive = receive_archive(browser, url, file_id, folder, "", visible, progress, drive=True)
            except (OSError, ValueError, KeyError, WebSocketException) as error:
                raise UpdateError(tr("다운로드용 브라우저에 연결이 끊겼습니다.")) from error
        finished = Path(tempfile.mkdtemp(prefix="Ready-", dir=downloads))
        try:
            return archive.rename(finished / archive.name)
        except OSError:
            with suppress(OSError):
                finished.rmdir()
            raise


def connect_drive_account(progress):
    base = account_folder("GoogleDrive")
    name, executable = installed_browser()
    profile = base / name
    profile.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        progress(tr("전용 브라우저에서 Google에 로그인한 다음 해당 브라우저 창을 닫으세요."))
        process = subprocess.Popen([
            str(executable), f"--user-data-dir={profile}", "--disable-background-mode",
            "--no-first-run", "--no-default-browser-check", "https://drive.google.com/",
        ])
        process.wait()
        if process.returncode:
            raise UpdateError(tr("Google 계정 연결용 브라우저가 종료되었습니다."))
