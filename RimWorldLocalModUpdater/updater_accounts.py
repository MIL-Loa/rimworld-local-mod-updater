"""Account controls for the updater's dedicated browser profiles."""
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from uuid import uuid4

from websocket import WebSocketException

from updater_core import UpdateError, is_link, update_lock
from updater_loverslab_browser import account_browser, account_folder, installed_browser
from updater_i18n import tr

PROFILES = ("Edge", "Chrome", "Edge-Recovery", "Chrome-Recovery", "WebView2")


def disconnect_download_account(provider):
    base = account_folder(provider)
    base.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        moved = []
        try:
            for name in PROFILES:
                profile = base / name
                if is_link(profile):
                    raise UpdateError(tr("연결된 브라우저 폴더를 지울 수 없습니다."))
                if profile.is_dir():
                    detached = base / f"signed-out-{uuid4().hex}"
                    profile.rename(detached)
                    moved.append((profile, detached))
        except (OSError, UpdateError) as error:
            for profile, detached in reversed(moved):
                detached.rename(profile)
            if isinstance(error, UpdateError):
                raise
            raise UpdateError(tr("전용 브라우저 창을 닫고 다시 로그아웃하세요.")) from error
        for _, detached in moved:
            shutil.rmtree(detached)


def drive_download_account_status():
    base = account_folder("GoogleDrive")
    candidates = [base / name / "Default" / "Network" / "Cookies" for name in ("Edge", "Chrome")]
    unavailable = False
    now = int((time.time() + 11644473600) * 1_000_000)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                if db.execute(
                    """SELECT 1 FROM cookies WHERE host_key IN ('.google.com', 'accounts.google.com')
                    AND name IN ('SID', '__Secure-1PSID', '__Secure-3PSID')
                    AND (expires_utc = 0 OR expires_utc > ?) LIMIT 1""", (now,)
                ).fetchone():
                    return tr("저장된 로그인 있음 · 로그인 창에서 계정 확인")
        except sqlite3.Error:
            unavailable = True
    return tr("확인 불가 · 전용 창을 닫고 다시 확인") if unavailable else tr("로그인 필요")


def connect_mega_account(progress):
    base = account_folder("MEGA")
    name, executable = installed_browser()
    profile = base / name
    profile.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        progress(tr("전용 MEGA 창에서 로그인한 뒤 닫으세요."))
        result = subprocess.run([str(executable), f"--user-data-dir={profile}", "--disable-background-mode",
                                 "--no-first-run", "https://mega.nz/login"], check=False)
        if result.returncode:
            raise UpdateError(tr('MEGA 로그인 창을 시작하지 못했습니다 (종료 코드 {0}).', result.returncode))


def mega_account_status():
    base = account_folder("MEGA")
    name, executable = installed_browser()
    profile = base / name
    if not (profile / "Default").is_dir():
        return tr("로그인 필요")
    with update_lock(base):
        try:
            with account_browser(executable, profile, visible=False) as browser:
                tabs = browser.call("Target.getTargets")["targetInfos"]
                tab = next((item for item in tabs if item["type"] == "page" and item["url"] == "about:blank"), None)
                if tab is None:
                    raise UpdateError(tr("MEGA 계정 확인 창을 찾지 못했습니다."))
                session = browser.call("Target.attachToTarget", {"targetId": tab["targetId"],
                                                                 "flatten": True})["sessionId"]
                page = browser.call("Page.navigate", {"url": "https://mega.nz/fm"}, session=session)
                if not page.get("errorText"):
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline:
                        state = browser.evaluate("""(() => {
                            if (!['mega.nz', 'www.mega.nz'].includes(location.hostname) ||
                                document.readyState !== 'complete') return null;
                            return {email: window.u_attr?.email || '', signedOut: location.pathname === '/login'};
                        })()""", session)
                        if isinstance(state, dict):
                            if state.get("email"):
                                return tr("로그인됨 · ") + " ".join(str(state["email"]).split())[:120]
                            if state.get("signedOut"):
                                return tr("로그인 필요")
                        time.sleep(0.4)
        except (OSError, ValueError, KeyError, WebSocketException) as error:
            raise UpdateError(tr("MEGA 브라우저 로그인 상태를 확인하지 못했습니다.")) from error
    return tr("확인 불가 · 로그인 창에서 확인")
