"""Windows WebView2 login and downloads using an updater-owned profile."""
import base64
import binascii
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from updater_core import UpdateError, loverslab_page, update_lock
from updater_loverslab import parse_loverslab_page
from updater_loverslab_browser import account_folder, downloaded_file
from updater_i18n import tr
from updater_download_progress import DownloadProgress

HELPER = Path(__file__).resolve().parent / "webview2" / "LoversLabWindow.exe"
DOWNLOAD_ID = "00000000-0000-0000-0000-000000000000"


class WebViewUnavailable(UpdateError):
    pass


def show_loverslab_window(profile, url="", preferred="", target=None, *, mode="", progress=None):
    window = tr("게시글") if mode == "community" else "LoversLab"
    if os.name != "nt":
        raise WebViewUnavailable(tr('{0} WebView2 창은 Windows에서 사용할 수 있습니다.', window))
    try:
        args = [str(HELPER), str(profile), url, preferred, str(target) if target else ""]
        if mode:
            args.append(mode)
        io_options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if progress is None:
            result = subprocess.run(args, timeout=22 if mode in {"account", "metadata"} else None,
                                    check=False, **io_options)
        else:
            result = stream_download_window(args, progress, **io_options)
    except FileNotFoundError as error:
        raise WebViewUnavailable(tr('{0} 창 구성 파일이 없습니다. ZIP 전체를 다시 풀어 주세요.', window)) from error
    except subprocess.TimeoutExpired as error:
        raise UpdateError(tr('{0} 페이지 응답을 기다리다 시간이 초과됐습니다.', window)) from error
    except OSError as error:
        raise UpdateError(tr('{0} 창을 실행할 수 없습니다.', window)) from error

    if result.returncode == 1:
        return None
    if result.returncode == 3:
        raise WebViewUnavailable(tr("Microsoft Edge WebView2 Runtime을 찾을 수 없습니다."))
    response = result.stdout.strip()
    if result.returncode:
        detail = response.decode("ascii") if re.fullmatch(rb"[0-9A-F]{8}", response) else tr('종료 코드 {0}', result.returncode)
        raise UpdateError(tr('{0} WebView2 창을 시작하지 못했습니다 ({1}).', window, detail))
    if target is None and not mode:
        return True
    try:
        return base64.b64decode(response, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeError) as error:
        info = tr("게시글 정보를") if mode == "community" else tr("파일 이름을")
        raise UpdateError(tr('{0} 창에서 받은 {1} 읽지 못했습니다.', window, info)) from error


def stream_download_window(args, progress, **io_options):
    response = b""
    with subprocess.Popen(args, **io_options) as process:
        for line in process.stdout:
            record = re.fullmatch(rb"DOWNLOAD ([0-9]{1,12}) ([0-9]{1,12})", line.strip())
            if record:
                received, total = map(int, record.groups())
                progress(DownloadProgress(received, total or None))
            elif line.strip() == b"DOWNLOAD RESET":
                progress(DownloadProgress(None))
            elif line.strip():
                response = line.strip()
        return subprocess.CompletedProcess(args, process.wait(), response)


def loverslab_account_status():
    base = account_folder()
    profile = base / "WebView2"
    if not profile.is_dir():
        return tr("로그인 필요")
    with update_lock(base):
        name = show_loverslab_window(profile, mode="account")
    if name is None:
        return tr("확인 불가 · 로그인 페이지에서 확인")
    return tr('로그인됨 · {0}', name) if name else tr("로그인 필요")


def lookup_loverslab_session(value):
    repo, page = loverslab_page(value)
    base = account_folder()
    profile = base / "WebView2"
    if not profile.is_dir():
        raise UpdateError(tr("설정에서 LoversLab에 로그인하세요."))
    with update_lock(base):
        html = show_loverslab_window(profile, page, mode="metadata")
    if html is None:
        raise UpdateError(tr("LoversLab 모드 페이지를 읽을 수 없습니다. 설정에서 로그인 상태를 확인하세요."))
    return parse_loverslab_page(repo, html)


def connect_loverslab_account(progress):
    base = account_folder()
    base.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        progress(tr("LoversLab 창에서 로그인한 뒤 닫으세요."))
        return show_loverslab_window(base / "WebView2")


def download_loverslab_webview(url, preferred, progress):
    if os.name != "nt":
        raise WebViewUnavailable(tr("LoversLab WebView2 창은 Windows에서 사용할 수 있습니다."))
    _, page = loverslab_page(url)
    base = account_folder()
    downloads = base / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    profile = base / "WebView2"
    # Let WebView2's host create staging after initializing the profile. On
    # Windows, TemporaryDirectory would replace inherited ACLs with mode 0700.
    folder = profile / "UpdaterDownloads" / f"Download-{uuid4().hex}"
    with update_lock(base):
        try:
            progress(tr("LoversLab 창을 여는 중…"))
            filename = show_loverslab_window(profile, page, preferred, folder / DOWNLOAD_ID, progress=progress)
            if filename is None:
                return None
            archive = downloaded_file(folder, DOWNLOAD_ID, filename)
            finished = Path(tempfile.mkdtemp(prefix="Ready-", dir=downloads))
            try:
                return archive.rename(finished / archive.name)
            except OSError:
                with suppress(OSError):
                    finished.rmdir()
                raise
        finally:
            shutil.rmtree(folder, ignore_errors=True)
