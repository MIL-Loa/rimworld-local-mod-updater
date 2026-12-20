"""Download MEGA public file links with MEGAcmd or an isolated browser."""
import os
import re
import subprocess
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from websocket import WebSocketException

from updater_core import ARCHIVE_SUFFIXES, IMAGE_ARCHIVE_SUFFIXES, MAX_DOWNLOAD, UpdateError, is_link, mega_page, update_lock
from updater_loverslab_browser import (
    BrowserInteractionRequired, account_browser, account_folder, installed_browser, receive_archive,
)
from updater_i18n import tr
from updater_download_progress import DownloadProgress

MEGA_PROGRESS = re.compile(r"\([0-9]{1,12}(?:[.,][0-9]+)?/([0-9]{1,12}(?:[.,][0-9]+)?)\s+"
                           r"([KMGT]?i?B):\s*([0-9]{1,3}(?:[.,][0-9]+)?)\s*%\)", re.I)
MEGA_UNITS = {unit: 1024**power for power, unit in enumerate(("B", "KB", "MB", "GB", "TB"))}


def mega_client():
    for variable in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(variable)
        if value and Path(value).is_absolute():
            executable = Path(value) / "MEGAcmd" / "MEGAclient.exe"
            if executable.is_file():
                return executable
    return None


def mega_cli_account_status():
    result = mega_account_command("whoami")
    email = re.search(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w.-]+\.[A-Za-z]{2,}", result.stdout)
    if result.returncode == 0 and email:
        return tr('로그인됨 · {0}', email[0])
    text = (result.stdout + result.stderr).casefold()
    return tr("로그인 필요") if "not logged" in text else tr("MEGAcmd 계정 확인 불가")


def connect_mega_cli_account(progress):
    client = mega_client()
    shell = client.with_name("MEGAcmdShell.exe") if client else None
    if not shell or not shell.is_file():
        raise UpdateError(tr("MEGAcmd 로그인 콘솔을 찾지 못했습니다."))
    progress(tr("MEGAcmd 콘솔에서 login 명령으로 로그인한 뒤 창을 닫으세요."))
    subprocess.run([str(shell)], creationflags=subprocess.CREATE_NEW_CONSOLE, check=False)


def disconnect_mega_cli_account():
    result = mega_account_command("logout")
    if result.returncode and "not logged" not in (result.stdout + result.stderr).casefold():
        raise UpdateError(tr("MEGAcmd 계정에서 로그아웃하지 못했습니다."))


def mega_account_command(command):
    client = mega_client()
    if not client:
        raise UpdateError(tr("MEGAcmd를 찾지 못했습니다."))
    try:
        return subprocess.run([str(client), command], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=15,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateError(tr("MEGAcmd 계정 명령을 실행할 수 없습니다.")) from error


def cli_download_progress(line):
    match = MEGA_PROGRESS.search(line)
    if not match:
        return None
    total, unit, percent = match.groups()
    size = int(float(total.replace(",", ".")) * MEGA_UNITS[unit.upper().replace("I", "")])
    if size > 0:
        fraction = min(float(percent.replace(",", ".")), 99.9) / 100
        return DownloadProgress(int(size * fraction), size, estimated=True)
    return None


def cli_archive(client, page, folder, progress):
    expired = threading.Event()
    try:
        with subprocess.Popen(
            [str(client), "get", page, str(folder)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            def stop_download():
                expired.set()
                with suppress(OSError):
                    process.kill()

            timeout = threading.Timer(900, stop_download)
            timeout.start()
            try:
                progress(DownloadProgress(0))
                for line in process.stdout:
                    state = cli_download_progress(line)
                    if state is not None:
                        progress(state)
                returncode = process.wait()
            except UpdateError:
                stop_download()
                raise
            finally:
                timeout.cancel()
    except OSError as error:
        raise BrowserInteractionRequired(tr("MEGAcmd 다운로드가 완료되지 않았습니다.")) from error
    if expired.is_set():
        raise BrowserInteractionRequired(tr("MEGAcmd 다운로드가 완료되지 않았습니다."))
    if returncode:
        raise BrowserInteractionRequired(tr("MEGAcmd 다운로드에 실패했습니다. 링크 또는 전송 한도를 확인하세요."))
    files = list(folder.iterdir())
    if len(files) != 1 or is_link(files[0]) or not files[0].is_file():
        raise BrowserInteractionRequired(tr("MEGAcmd에서 완성된 단일 파일을 찾지 못했습니다."))
    archive = files[0]
    if not 0 < archive.stat().st_size <= MAX_DOWNLOAD:
        raise UpdateError(tr("압축 파일이 비어 있거나 1GB를 초과합니다."))
    if archive.suffix.casefold() not in (*ARCHIVE_SUFFIXES, *IMAGE_ARCHIVE_SUFFIXES):
        raise UpdateError(tr("받은 MEGA 파일의 확장자가 지원되는 모드 압축 형식이 아닙니다."))
    size = archive.stat().st_size
    progress(DownloadProgress(size, size))
    return archive


def download_mega(value, progress, *, visible=False):
    key, page = mega_page(value)
    client = mega_client() if not visible else None
    if not visible and not client:
        raise BrowserInteractionRequired(tr("MEGAcmd가 설치되어 있지 않습니다."))

    base = account_folder("MEGA")
    downloads = base / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    with update_lock(base), tempfile.TemporaryDirectory(prefix="Download-", dir=downloads, ignore_cleanup_errors=True) as scratch:
        folder = Path(scratch)
        if visible:
            name, executable = installed_browser()
            try:
                with account_browser(executable, base / name, visible=True) as browser:
                    progress(tr("전용 MEGA 창에서 브라우저 다운로드를 누르세요."))
                    archive = receive_archive(browser, page, key, folder, "", True, progress, mega=True)
            except (OSError, ValueError, KeyError, WebSocketException) as error:
                raise UpdateError(tr("다운로드용 브라우저에 연결이 끊겼습니다.")) from error
        else:
            progress(tr("MEGAcmd로 공유 파일을 내려받는 중…"))
            archive = cli_archive(client, page, folder, progress)

        finished = Path(tempfile.mkdtemp(prefix="Ready-", dir=downloads))
        try:
            return archive.rename(finished / archive.name)
        except OSError:
            with suppress(OSError):
                finished.rmdir()
            raise
