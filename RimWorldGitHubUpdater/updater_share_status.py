"""Check public file links without downloading their contents."""
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request

from updater_community import find_cloud_files
from updater_core import AllowedRedirect, UpdateError, mega_page
from updater_drive import DRIVE_DOWNLOAD_HOSTS, download_location

AVAILABLE = "공유 링크 유효"
EXPIRED = "공유 링크 만료·삭제"
RESTRICTED = "공유 링크 접근 제한"
UNAVAILABLE = "공유 링크 확인 불가"
MISSING_OR_PRIVATE = "공유 링크 확인 불가 · 삭제 또는 비공개"
MEGA_API_HOST = "g.api.mega.co.nz"
MAX_PROBE = 64 * 1024


def probe_drive(value):
    url, _ = download_location(value)
    hosts = DRIVE_DOWNLOAD_HOSTS | {"accounts.google.com"}
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 RimWorld-Mod-Updater",
        "Accept-Language": "en-US,en;q=0.9",
        "Range": "bytes=0-0",
    })
    try:
        with urllib.request.build_opener(AllowedRedirect(hosts)).open(request, timeout=10) as response:
            if urllib.parse.urlsplit(response.geturl()).netloc == "accounts.google.com":
                return RESTRICTED
            content_type = response.headers.get_content_type()
            if response.status == 206 or response.headers.get_filename() or content_type in {
                "application/octet-stream", "application/zip", "application/x-7z-compressed", "application/vnd.rar",
            } or content_type.startswith("image/"):
                return AVAILABLE
            if content_type == "text/html":
                page = response.read(MAX_PROBE).decode("utf-8", errors="replace").casefold()
                if "link has expired" in page or "공유 링크가 만료" in page:
                    return EXPIRED
                if "you need access" in page or "request access" in page or "액세스 권한" in page:
                    return RESTRICTED
                if "file you have requested does not exist" in page or "파일이 존재하지 않습니다" in page:
                    return MISSING_OR_PRIVATE
                if 'id="download-form"' in page or "can't scan this file for viruses" in page:
                    return AVAILABLE
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 410:
            return EXPIRED
        if error.code == 404:
            return MISSING_OR_PRIVATE
        if error.code in (401, 403):
            return RESTRICTED
    except (OSError, UpdateError):
        pass
    return UNAVAILABLE


def probe_mega(value):
    repo, _ = mega_page(value)
    file_id = repo.rsplit("/", 1)[-1]
    # Only the public handle is needed for the metadata request.
    request = urllib.request.Request(f"https://{MEGA_API_HOST}/cs?id={secrets.randbelow(10**10)}",
                                    data=json.dumps([{"a": "g", "p": file_id}]).encode("ascii"),
                                    headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(AllowedRedirect({MEGA_API_HOST})).open(request, timeout=10) as response:
            result = json.loads(response.read(MAX_PROBE + 1))
    except (OSError, UpdateError, ValueError):
        return UNAVAILABLE
    item = result[0] if isinstance(result, list) and result else result
    code = item.get("e", 0) if isinstance(item, dict) else item
    if code in (-8, -9):
        return EXPIRED
    if code in (-11, -16):
        return RESTRICTED
    if isinstance(item, dict) and code == 0 and type(item.get("s")) is int and item["s"] >= 0:
        return AVAILABLE
    return UNAVAILABLE


def share_status(entry):
    if entry.is_mega:
        return probe_mega(entry.url)
    if entry.is_drive:
        return probe_drive(entry.url)
    if not entry.is_community or entry.is_community_original:
        return ""
    try:
        links = find_cloud_files(entry.url)
    except (UpdateError, OSError, ValueError):
        return "게시글 확인 불가"
    results = [(probe_drive if link.provider == "Google Drive" else probe_mega)(link.url) for link in links]
    if not results:
        return ""
    expired = results.count(EXPIRED)
    if expired == len(results):
        return EXPIRED
    if expired:
        return f"공유 링크 일부 만료·삭제 ({expired}/{len(results)})"
    if all(result == results[0] for result in results):
        return results[0]
    return "공유 링크 일부 확인 불가"
