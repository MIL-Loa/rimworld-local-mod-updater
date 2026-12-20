"""Player-initiated downloads using an isolated, local browser profile."""
import json
import os
import re
import subprocess
import tempfile
import time
from collections import deque
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from websocket import WebSocketException, WebSocketTimeoutException, create_connection

from updater_core import (
    ARCHIVE_SUFFIXES, IMAGE_ARCHIVE_SUFFIXES, LOVERSLAB_HOSTS, MAX_DOWNLOAD, MEGA_HOSTS,
    UpdateError, is_link, loverslab_page, mega_page, safe_folder_name, update_lock,
)
from updater_i18n import tr
from updater_download_progress import DownloadProgress

DOWNLOAD_ACTION = Path(__file__).with_name("loverslab_download.js").read_text(encoding="utf-8").strip()
PAGE_STATE = """(() => ({
    url: location.href,
    ready: document.readyState === 'complete',
    links: """ + DOWNLOAD_ACTION + """(null)
}))()"""


class BrowserInteractionRequired(UpdateError):
    pass


class BrowserStartError(UpdateError):
    pass


class BrowserExitedNormally(BrowserStartError):
    pass


def account_folder(provider="LoversLab"):
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local or not Path(local).is_absolute():
        raise UpdateError(tr("브라우저 계정 다운로드에는 Windows 사용자 계정이 필요합니다."))
    return Path(local) / "RimWorldGitHubUpdater" / provider


def installed_browsers():
    roots = [Path(os.environ[var]) for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
             if os.environ.get(var) and Path(os.environ[var]).is_absolute()]
    browsers = []
    for name, binary in (("Edge", "Microsoft/Edge/Application/msedge.exe"),
                         ("Chrome", "Google/Chrome/Application/chrome.exe")):
        for root in roots:
            executable = root / binary
            if executable.is_file():
                browsers.append((name, executable))
                break
    if not browsers:
        raise UpdateError(tr("계정 다운로드를 사용하려면 Microsoft Edge 또는 Google Chrome을 설치하세요."))
    return browsers


def dedicated_profiles(base):
    """Use the same preference and fallback order for login, status and downloads."""
    profiles = []
    for name, executable in installed_browsers():
        profiles.append((name, executable, base / name))
        recovery = base / f"{name}-Recovery"
        if (recovery / "Default").is_dir():
            profiles.append((name, executable, recovery))
    preferred = ""
    with suppress(OSError, UnicodeError):
        preferred = (base / "last-browser-profile").read_text(encoding="ascii").strip()
    profiles.sort(key=lambda item: ((item[2] / "Default").is_dir(), item[2].name == preferred), reverse=True)
    return profiles


def installed_browser():
    return installed_browsers()[0]


def site_url(url):
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.netloc.lower() in LOVERSLAB_HOSTS
    except ValueError:
        return False


def file_key(url):
    if not site_url(url):
        return None
    try:
        return loverslab_page(url)[0]
    except UpdateError:
        return None


def download_link(state, key, preferred, visited):
    if file_key(state.get("url", "")) != key:
        return None
    links = {}
    names = preferred.strip().casefold()
    for link in state.get("links", ()):
        if not isinstance(link, (list, tuple)) or not link:
            continue
        href, *labels = link
        if not isinstance(href, str) or file_key(href) != key or parse_qs(urlsplit(href).query).get("do") != ["download"]:
            continue
        match = bool(names and any(isinstance(label, str) and label.strip().casefold() == names for label in labels))
        links[href] = links.get(href, False) or match
    if len(links) == 1:
        only = next(iter(links))
        return only if only not in visited else None
    matching = [href for href, matches in links.items() if matches]
    return matching[0] if len(matching) == 1 and matching[0] not in visited else None


class BrowserConnection:
    def __init__(self, socket):
        self.socket = socket
        self.sequence = 0
        self.events = deque()

    def receive(self, timeout):
        self.socket.settimeout(timeout)
        data = self.socket.recv()
        if not data:
            raise UpdateError(tr("다운로드용 브라우저가 닫혔습니다."))
        return json.loads(data)

    def call(self, method, params=None, *, session=None):
        self.sequence += 1
        command = {"id": self.sequence, "method": method, "params": params or {}}
        if session:
            command["sessionId"] = session
        self.socket.send(json.dumps(command))
        deadline = time.monotonic() + 8
        while (remaining := deadline - time.monotonic()) > 0:
            reply = self.receive(remaining)
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    raise UpdateError(tr("다운로드용 브라우저가 제어 요청을 처리하지 못했습니다."))
                return reply.get("result", {})
            if reply.get("method", "").startswith("Browser.download"):
                self.events.append(reply)
        raise UpdateError(tr("다운로드용 브라우저의 응답이 지연되었습니다."))

    def evaluate(self, expression, session):
        reply = self.call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "userGesture": True,
        }, session=session)
        return reply.get("result", {}).get("value")


def connect_browser(process, port_file):
    failure = tr("브라우저가 15초 안에 로컬 제어 포트를 열지 않았습니다.")
    deadline = time.monotonic() + 15
    exited = False
    while (now := time.monotonic()) < deadline:
        code = process.poll()
        if code == 0 and not exited:
            # A launcher can hand off to another process before the port file is written.
            exited = True
            deadline = min(deadline, now + 4)
        elif code is not None and code != 0:
            raise BrowserStartError(tr('브라우저가 연결 전에 종료되었습니다 (종료 코드 {0}).', code))
        try:
            port, endpoint = port_file.read_text(encoding="ascii").splitlines()[:2]
            if port.isascii() and port.isdecimal() and 0 < int(port) <= 65535 and re.fullmatch(
                r"/devtools/browser/[0-9a-f-]+", endpoint
            ):
                failure = tr("브라우저의 로컬 제어 포트에 연결하지 못했습니다.")
                socket = create_connection(f"ws://127.0.0.1:{port}{endpoint}", timeout=2, suppress_origin=True,
                                           http_no_proxy=["127.0.0.1"])
                return BrowserConnection(socket)
        except (OSError, ValueError, WebSocketException):
            pass
        time.sleep(0.2)
    if exited:
        raise BrowserExitedNormally(tr("실행 프로세스가 코드 0으로 종료됐지만 제어 연결이 열리지 않았습니다."))
    raise BrowserStartError(failure)


@contextmanager
def account_browser(executable, profile, *, visible):
    endpoint = profile / "DevToolsActivePort"
    try:
        if is_link(profile) or is_link(profile / "Default"):
            raise BrowserStartError(tr("전용 브라우저 프로필을 준비하지 못했습니다."))
        profile.mkdir(parents=True, exist_ok=True)
        endpoint.unlink(missing_ok=True)
    except OSError as error:
        raise BrowserStartError(tr("전용 브라우저 프로필을 준비하지 못했습니다.")) from error
    options = [str(executable), f"--user-data-dir={profile}", "--remote-debugging-port=0",
               "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
               "--disable-background-mode"]
    if profile.parent.name == "LoversLab":
        options.append("--profile-directory=Default")
    if not visible:
        options.append("--headless=new")
    try:
        process = subprocess.Popen([*options, "about:blank"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        code = getattr(error, "winerror", None) or error.errno
        detail = tr(' (시스템 오류 {0})', code) if code is not None else ""
        raise BrowserStartError(tr('브라우저를 실행할 수 없습니다{0}.', detail)) from error
    browser = None
    try:
        browser = connect_browser(process, endpoint)
        yield browser
    finally:
        if browser:
            try:
                browser.socket.settimeout(1)
                browser.socket.send(json.dumps({"id": 0, "method": "Browser.close"}))
            except (OSError, WebSocketException):
                pass
            with suppress(OSError, WebSocketException):
                browser.socket.close(timeout=0.5)
        with suppress(OSError):
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=5)
        with suppress(OSError):
            endpoint.unlink(missing_ok=True)


def downloaded_file(folder, guid, filename):
    if not re.fullmatch(r"[0-9a-fA-F-]{32,40}", guid):
        raise UpdateError(tr("브라우저가 보내 준 다운로드 식별자가 올바르지 않습니다."))
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    suffix = Path(name).suffix.casefold()
    if suffix not in (*ARCHIVE_SUFFIXES, *IMAGE_ARCHIVE_SUFFIXES):
        raise UpdateError(tr("브라우저에서 받은 파일이 지원하는 모드 압축 파일 형식이 아닙니다."))
    if not safe_folder_name(name) or len(name.encode("utf-16-le")) > 200:
        name = "download" + suffix
    file = folder / guid
    if is_link(file) or not file.is_file() or not 0 < file.stat().st_size <= MAX_DOWNLOAD:
        raise UpdateError(tr("내려받은 파일이 없거나 파일 크기 제한(1GB)을 벗어났습니다."))
    target = folder / name
    return file if target == file else file.rename(target)


def blank_page(browser):
    tabs = browser.call("Target.getTargets")["targetInfos"]
    tab = next((item for item in tabs if item["type"] == "page" and item["url"] == "about:blank"), None)
    if not tab:
        raise UpdateError(tr("다운로드용 브라우저 탭을 찾지 못했습니다."))
    return browser.call("Target.attachToTarget", {"targetId": tab["targetId"], "flatten": True})["sessionId"]


def receive_archive(browser, page_url, key, folder, preferred, visible, progress, *, drive=False, mega=False):
    session = blank_page(browser)
    browser.call("Browser.setDownloadBehavior", {"behavior": "allowAndName", "downloadPath": str(folder),
                                                  "eventsEnabled": True})
    page = browser.call("Page.navigate", {"url": page_url}, session=session)
    frame = page["frameId"]
    if page.get("errorText") and not page.get("isDownload") and page["errorText"] != "net::ERR_ABORTED":
        raise UpdateError(tr("브라우저에서 등록한 파일 페이지를 열 수 없습니다."))

    deadline = time.monotonic() + (600 if visible else 25)
    visited = set()
    guid = filename = ""
    current_key = None
    report_at = 0
    while time.monotonic() < deadline:
        if check := getattr(progress, "check_cancel", None):
            check()
        if not guid and not (drive or mega):
            state = browser.evaluate(PAGE_STATE, session)
            if isinstance(state, dict):
                current_key = file_key(state.get("url", ""))
            if isinstance(state, dict) and state.get("ready") and len(visited) < 3:
                href = download_link(state, key, preferred, visited)
                if href:
                    request = json.dumps({"href": href, "links": state["links"]})
                    if browser.evaluate(DOWNLOAD_ACTION + f"({request})", session):
                        visited.add(href)
        if browser.events:
            event = browser.events.popleft()
        else:
            try:
                event = browser.receive(0.65)
            except WebSocketTimeoutException:
                continue
        params = event.get("params", {})
        if event.get("method") == "Browser.downloadWillBegin" and params.get("frameId") == frame and not guid:
            url = params.get("url", "")
            if mega:
                parsed = urlsplit(url.removeprefix("blob:"))
                active_page = browser.evaluate("location.href", session) or ""
                if (parsed.scheme != "https" or parsed.netloc.lower() not in MEGA_HOSTS
                        or mega_page(active_page) != (key, page_url)):
                    raise UpdateError(tr("등록된 MEGA 링크에서 내려받는 파일인지 확인할 수 없습니다."))
            elif drive:
                parsed = urlsplit(url)
                host = parsed.netloc.lower()
                file_ids = parse_qs(parsed.query).get("id", ())
                google_download_host = host in {"drive.google.com", "drive.usercontent.google.com"} or re.fullmatch(
                    r"doc-[a-z0-9-]+-docs\.googleusercontent\.com", host
                )
                if parsed.scheme != "https" or not google_download_host or (file_ids and tuple(file_ids) != (key,)):
                    raise UpdateError(tr("등록된 구글 드라이브 파일의 다운로드 주소인지 확인할 수 없습니다."))
            else:
                if not site_url(url):
                    raise UpdateError(tr("외부 사이트에 보관된 파일입니다. [받은 파일 선택]으로 적용하세요."))
                if (file_key(url) or current_key) != key:
                    raise UpdateError(tr("등록된 모드 페이지에서 받는 파일인지 확인할 수 없습니다."))
            guid, filename = params["guid"], params["suggestedFilename"]
            deadline = time.monotonic() + 900
            progress(DownloadProgress(0))
        if event.get("method") != "Browser.downloadProgress" or not guid or params.get("guid") != guid:
            continue
        if params.get("state") == "canceled":
            raise UpdateError(tr("모드 파일 다운로드가 취소되었습니다."))
        if params.get("receivedBytes", 0) > MAX_DOWNLOAD or params.get("totalBytes", 0) > MAX_DOWNLOAD:
            browser.call("Browser.cancelDownload", {"guid": guid})
            raise UpdateError(tr("압축 파일이 1GB를 초과합니다."))
        if params.get("state") == "completed":
            archive = downloaded_file(folder, guid, filename)
            size = archive.stat().st_size
            progress(DownloadProgress(size, size))
            return archive
        if time.monotonic() >= report_at:
            progress(DownloadProgress(int(params.get("receivedBytes", 0)), int(params.get("totalBytes", 0)) or None))
            report_at = time.monotonic() + 0.25
    if not visible and not guid:
        raise BrowserInteractionRequired(tr("로그인, 사이트 확인 또는 다운로드 파일 선택이 필요합니다."))
    raise UpdateError(tr("파일 다운로드가 제한 시간 안에 완료되지 않았습니다."))


def download_with_account(url, preferred, progress, *, visible=False):
    key, page = loverslab_page(url)
    base = account_folder()
    downloads = base / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    with update_lock(base), tempfile.TemporaryDirectory(prefix="Download-", dir=downloads) as scratch:
        preference = base / "last-browser-profile"
        profiles = dedicated_profiles(base)
        if not visible:
            profiles = [candidate for candidate in profiles if (candidate[2] / "Default").is_dir()]
            if not profiles:
                raise BrowserInteractionRequired(tr("전용 브라우저에서 LoversLab 계정에 처음 로그인해야 합니다."))

        pending = deque(profiles)
        with ExitStack() as browser_session:
            failures = []
            while pending:
                name, executable, profile = pending.popleft()
                label = name if profile.name == name else tr('{0} 복구 프로필', name)
                progress(tr('LoversLab 전용 {0}에 연결하는 중…', label))
                try:
                    browser = browser_session.enter_context(account_browser(executable, profile, visible=visible))
                except BrowserStartError as error:
                    failures.append(f"{label} · {error}")
                    if visible and profile.name == name and isinstance(error, BrowserExitedNormally):
                        recovery = (name, executable, base / f"{name}-Recovery")
                        if recovery not in profiles:
                            pending.append(recovery)
                else:
                    break
            else:
                details = "\n".join(failures)
                if not visible:
                    raise BrowserInteractionRequired(tr('전용 브라우저를 백그라운드에서 연결하지 못했습니다.\n{0}', details))
                raise BrowserStartError(tr('LoversLab 전용 브라우저에 연결하지 못했습니다.\n{0}', details))
            try:
                progress(tr('열린 {0} 창에서 로그인하거나 다운로드 파일을 선택하세요.', name) if visible
                         else tr("저장된 LoversLab 로그인으로 다운로드를 확인하는 중…"))
                downloaded = receive_archive(browser, page, key, Path(scratch), preferred, visible, progress)
            except (OSError, ValueError, KeyError, WebSocketException) as error:
                raise UpdateError(tr("다운로드용 브라우저에 연결이 끊겼습니다. 다시 시도하거나 받은 파일을 선택하세요.")) from error
        with suppress(OSError):
            preference.write_text(profile.name, encoding="ascii")
        # Keep the completed archive available for the existing installation flow.
        finished = Path(tempfile.mkdtemp(prefix="Ready-", dir=downloads))
        return downloaded.rename(finished / downloaded.name)


def tidy_account_download(folder):
    with suppress(UpdateError, OSError):
        roots = {account_folder() / "Downloads", account_folder("GoogleDrive") / "Downloads",
                 account_folder("MEGA") / "Downloads", account_folder("Community") / "Downloads"}
        if folder.parent in roots and folder.name.startswith("Ready-"):
            folder.rmdir()
