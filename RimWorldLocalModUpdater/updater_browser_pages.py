"""Read supported pages using the updater's existing provider-specific browser profiles."""
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from websocket import WebSocketException

from updater_core import UpdateError, is_link, community_page, loverslab_page, update_lock
from updater_i18n import tr
from updater_loverslab import parse_loverslab_page
from updater_loverslab_browser import (
    account_browser, account_folder, dedicated_profiles, site_url, file_key, blank_page,
)


ACCOUNT_STATE = Path(__file__).with_name("loverslab_account.js").read_text(encoding="utf-8")
ACCOUNT_URL = "https://www.loverslab.com/settings/"


def profile_for(base):
    _, executable, profile = dedicated_profiles(base)[0]
    if is_link(profile) or is_link(profile / "Default"):
        raise UpdateError(tr("전용 브라우저 프로필을 준비하지 못했습니다."))
    return executable, profile


def connect_loverslab_account(progress):
    base = account_folder()
    base.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        executable, profile = profile_for(base)
        profile.mkdir(parents=True, exist_ok=True)
        progress(tr("LoversLab에서 로그인 유지를 선택하고 로그인한 뒤 전용 창을 닫으세요."))
        # The login window has no remote debugging or page automation.
        result = subprocess.run([str(executable), f"--user-data-dir={profile}", "--disable-background-mode",
                                 "--profile-directory=Default", "--no-first-run", "https://www.loverslab.com/login/"], check=False)
        if result.returncode:
            raise UpdateError(tr("LoversLab 로그인 창을 열 수 없습니다."))
        (base / "last-browser-profile").write_text(profile.name, encoding="ascii")
    return True


def accepted_page(mode, key, url):
    if mode == "account":
        if not site_url(url):
            return False
        path = urlsplit(url).path.rstrip("/").casefold()
        return path in ("", "/index.php", "/settings", "/login", "/forums") or path.startswith("/settings/")
    if mode == "metadata":
        return file_key(url) == key
    if mode == "community":
        try:
            return community_page(url)[0] == key
        except (UpdateError, ValueError):
            return False
    return False


def read_account(browser, session, visible):
    # Navigation completion can precede the account menu. Wait for positive evidence.
    deadline = time.monotonic() + (90 if visible else 8)
    guest_since = unknown_since = None
    verifying = False
    while time.monotonic() < deadline:
        time.sleep(0.4)
        result = browser.evaluate(ACCOUNT_STATE, session)
        state = result.get("state") if isinstance(result, dict) else None
        now = time.monotonic()
        if state == "member":
            name = result.get("name")
            return ("member", name.strip()[:90] if isinstance(name, str) else "")
        if state == "guest":
            guest_since = now if guest_since is None else guest_since
            if now - guest_since >= 1.5:
                return ("guest", "")
        else:
            guest_since = None
        if state == "verification":
            verifying = True
            if not visible:
                return ("verification", "")
        if state == "unknown":
            verifying = False
            unknown_since = now if unknown_since is None else unknown_since
            if now - unknown_since >= 6:
                break
        else:
            unknown_since = None
    return ("verification" if verifying else "unknown", "")


def read_page(browser, url, key, mode, *, visible=False):
    session = blank_page(browser)
    target = browser.call("Page.navigate", {"url": url}, session=session)
    if target.get("errorText"):
        raise UpdateError(tr("브라우저에서 등록한 파일 페이지를 열 수 없습니다."))
    if mode == "account":
        return read_account(browser, session, visible)
    deadline = time.monotonic() + (150 if mode == "community" else 20)
    while time.monotonic() < deadline:
        time.sleep(0.4)
        current = browser.evaluate("document.readyState === 'complete' ? location.href : ''", session)
        if not isinstance(current, str) or not current or not accepted_page(mode, key, current):
            continue
        # Re-check the URL with the page snapshot in case of a redirect between calls.
        result = browser.evaluate("({url:location.href,html:document.documentElement.outerHTML.slice(0,2000000)})",
                                  session)
        if not isinstance(result, dict) or result.get("url") != current or not isinstance(result.get("html"), str):
            continue
        if mode == "metadata":
            return parse_loverslab_page(key, result["html"])
        from updater_community import parse_post
        if parse_post(current, result["html"]).found_body:
            return current, result["html"]
    raise UpdateError(tr("등록한 페이지를 읽지 못했습니다. 로그인 상태와 주소를 확인하세요."))


def browser_page(mode, key, url, *, progress=None):
    if not accepted_page(mode, key, url):
        raise UpdateError(tr("등록한 페이지를 읽지 못했습니다. 로그인 상태와 주소를 확인하세요."))
    community = mode == "community"
    base = account_folder("Community" if community else "LoversLab")
    base.mkdir(parents=True, exist_ok=True)
    with update_lock(base):
        executable, profile = profile_for(base)
        if not community and not (profile / "Default").is_dir():
            if mode == "account":
                return ("guest", "")
            raise UpdateError(tr("설정에서 LoversLab에 로그인하세요."))
        try:
            with account_browser(executable, profile, visible=community) as browser:
                result = read_page(browser, url, key, mode)
            if mode != "account" or result[0] not in {"verification", "unknown"}:
                return result
            # Same isolated profile, with a normal visible browser for user interaction.
            if progress:
                progress(tr("전용 창에서 LoversLab의 사이트 확인을 완료해 주세요. 계정이 확인되면 창이 닫힙니다."))
            with account_browser(executable, profile, visible=True) as browser:
                return read_page(browser, url, key, mode, visible=True)
        except (OSError, KeyError, WebSocketException, ValueError) as error:
            raise UpdateError(tr("다운로드용 브라우저에 연결이 끊겼습니다.")) from error


def loverslab_account_status(progress=None):
    state, name = browser_page("account", "", ACCOUNT_URL, progress=progress)
    if state == "member":
        return tr("로그인됨 · {0}", name) if name else tr("로그인됨 · 계정명 미표시")
    if state == "guest":
        return tr("로그인 필요")
    if state == "verification":
        return tr("사이트 확인 미완료 · [상태 확인]을 다시 눌러 주세요.")
    return tr("계정 메뉴를 찾지 못했습니다. [로그인 / 계정 열기]에서 로그인 유지를 확인하세요.")


def lookup_loverslab_session(value):
    repo, page = loverslab_page(value)
    return browser_page("metadata", repo, page)
