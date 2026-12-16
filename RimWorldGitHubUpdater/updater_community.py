"""Find cloud files and original images linked in Korean community posts."""
import base64
import binascii
import json
import re
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path

from updater_core import (
    API_LIMIT, ARCA_IMAGE_HOSTS, DC_ORIGINAL_HOST, DRIVE_HOST, EXTERNAL_ARCHIVE_SIGNATURE, EXTERNAL_ARCHIVE_TYPES,
    IMAGE_ARCHIVE_SUFFIXES, MAX_DOWNLOAD, MEGA_HOSTS, AllowedRedirect, UpdateError, arca_original_page,
    community_original_page, community_page, copy_archive, drive_page, embedded_archive_header, mega_page,
    repo_slug, safe_folder_name, update_lock, validate_url,
)
from updater_loverslab_browser import account_folder
from updater_loverslab_webview import show_loverslab_window
from updater_i18n import tr

HEAD_BYTES = 128 * 1024
TAIL_BYTES = 65557  # ZIP end record plus the longest permitted comment.
DC_POST_HOSTS = {"gall.dcinside.com", "m.dcinside.com"}
ARCA_POST_HOSTS = {"arca.live", "www.arca.live"}
DC_IMAGE_HOSTS = {DC_ORIGINAL_HOST} | {
    f"{prefix}{number}.{domain}"
    for prefix in ("dcimg", "dccdn")
    for number in ("", *map(str, range(1, 33)))
    for domain in ("dcinside.com", "dcinside.co.kr")
}
POST_CLASSES = {
    "dc": {"write_div", "appending_file", "view_content_wrap", "thum-txtin"},
    "arca": {"article-content"},
}
VOID_TAGS = set("area base br col embed hr img input link meta param source track wbr".split())
BLOCK_TAGS = set("br div h1 h2 h3 h4 h5 h6 hr li ol p pre section table td tr ul".split())
CLOUD_HOST_PATTERN = "|".join(map(re.escape, sorted(MEGA_HOSTS | {DRIVE_HOST})))
CLOUD_URL = re.compile(rf"(?:(?<![\w./@%?&=-])https://|(?<![\w./:@%?&=-])(?://)?)(?:{CLOUD_HOST_PATTERN})"
                       r"(?=[/#?])[A-Za-z0-9_./~%?&=+#:@!$*,;()\-]+", re.IGNORECASE | re.ASCII)
BASE64_TOKEN = re.compile(r"(?<![A-Za-z0-9+/=_%-])[A-Za-z0-9+/_-]{24,4096}={0,2}(?![A-Za-z0-9+/=_%-])")
POPUP = re.compile(r"""(?:imgPop|viewimagePop)\(\s*['"]([^'"]+)""", re.IGNORECASE)
BYTE_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)", re.ASCII)


@dataclass(frozen=True)
class Original:
    url: str
    name: str
    kind: str = ""


@dataclass(frozen=True)
class CloudFile:
    url: str
    name: str
    provider: str


def community_file_key(item):
    if isinstance(item, CloudFile):
        return repo_slug(item.url)
    parts = urllib.parse.urlsplit(item.url)
    if parts.netloc.lower() in DC_IMAGE_HOSTS:
        image_id = urllib.parse.parse_qs(parts.query).get("no", [""])[0]
        return f"{DC_ORIGINAL_HOST}/{image_id}"
    # Original Arca links reissue the query signature for the same image.
    return parts._replace(netloc="arca.live", query="", fragment="").geturl()


def image_hosts(post):
    return ARCA_IMAGE_HOSTS if urllib.parse.urlsplit(post).netloc in ARCA_POST_HOSTS else DC_IMAGE_HOSTS


def original_url(value, post, *, explicit=False):
    address = urllib.parse.urljoin(post, value.strip().replace(r"\&", "&"))
    parts = urllib.parse.urlsplit(address)
    host = parts.netloc.lower()
    if parts.scheme != "https" or host not in image_hosts(post):
        return ""
    parameters = urllib.parse.parse_qs(parts.query)
    if host in ARCA_IMAGE_HOSTS:
        # Do not invent authorization parameters. Preserve the signed query
        # published by the post and request the site's original image variant.
        if parameters.get("type") != ["orig"] and not explicit and not (
            parameters.get("key") and parameters.get("expires")
        ):
            return ""
        try:
            return arca_original_page(address)[1]
        except UpdateError:
            return ""

    if host == DC_ORIGINAL_HOST and parts.path.lower() == "/download.php":
        try:
            return community_original_page(address)[1]
        except UpdateError:
            return ""
    if (not explicit or parts.path.lower() not in {"/viewimagepop.php", "/viewimage.php"}
            or len(parameters.get("no", [])) != 1):
        return ""
    if parameters.keys() - {"no", "id"}:
        return ""
    return parts._replace(path="/viewimage.php", fragment="").geturl()


def is_original_response(url, post):
    if not original_url(url, post, explicit=True):
        return False
    parts = urllib.parse.urlsplit(url)
    if parts.netloc.lower() in ARCA_IMAGE_HOSTS:
        return urllib.parse.parse_qs(parts.query).get("type") == ["orig"]
    return parts.path.lower() in {"/viewimage.php", "/download.php"}


class PostContent(HTMLParser):
    def __init__(self, post, *, include_images=True):
        super().__init__()
        self.post = post
        self.arca = urllib.parse.urlsplit(post).netloc in ARCA_POST_HOSTS
        self.classes = POST_CLASSES["arca" if self.arca else "dc"]
        self.include_images = include_images
        self.found_body = False
        self.stack = []
        self.originals = {}
        self.cloud_files = {}
        self.text = []
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        body = bool(self.classes.intersection((attrs.get("class") or "").split()))
        inside = (self.stack and self.stack[-1][1]) or body
        if tag in {"script", "style", "template"}:
            inside = False
        elif body:
            self.found_body = True
        if tag not in VOID_TAGS:
            self.stack.append((tag, inside))
        if not inside:
            return
        if tag in BLOCK_TAGS:
            self.text.append("\n")
        if tag == "a":
            self.finish_anchor()
            self.text.append("\n")
            self.anchor = attrs.get("href") or "", attrs.get("title") or "", len(self.text)
        if not self.include_images or tag not in {"img", "a"}:
            return
        raw = ""
        explicit = False
        if self.arca:
            original = attrs.get("data-original")
            raw = original or attrs.get("href" if tag == "a" else "data-src") or attrs.get("src") or ""
            explicit = bool(original)
        else:
            href = attrs.get("href") or ""
            popup = POPUP.search((attrs.get("onclick") or "") + " " + href)
            raw = popup[1] if popup else href
            explicit = True
        self.add_original(raw, explicit=explicit)

    def add_original(self, raw, *, explicit=False):
        if not raw:
            return
        try:
            url = original_url(raw, self.post, explicit=explicit)
        except ValueError:
            return
        if url and url not in self.originals:
            parts = urllib.parse.urlsplit(url)
            if self.arca:
                name = urllib.parse.unquote(parts.path.rsplit("/", 1)[-1])
            else:
                name = urllib.parse.parse_qs(parts.query).get("f_no", [""])[0]
            if not name or len(name) > 45:
                name = tr('원본 이미지 {0}', len(self.originals) + 1)
            self.originals[url] = Original(url, name)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                if tag == "a":
                    self.finish_anchor()
                    self.text.append("\n")
                if self.stack[index][1] and tag in BLOCK_TAGS:
                    self.text.append("\n")
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][1]:
            self.text.append(data)

    def close(self):
        super().close()
        self.finish_anchor()
        post_text = "".join(self.text)
        for match in CLOUD_URL.finditer(post_text):
            self.add_cloud_file(match[0].rstrip(".,;!?)"))
        for match in BASE64_TOKEN.finditer(post_text):
            self.add_encoded_file(match[0])

    def finish_anchor(self):
        if self.anchor is not None:
            href, title, start = self.anchor
            self.anchor = None
            label = title or "".join(self.text[start:])
            self.add_cloud_file(href, label)
            token = href.strip()
            if token.lower().startswith("base64:"):
                token = token[7:].strip()
            if BASE64_TOKEN.fullmatch(token):
                self.add_encoded_file(token, label)

    def add_encoded_file(self, token, title=""):
        # Only forward a decoded URL to the same provider and image parsers as a plain link.
        padded = token if token.endswith("=") else token + "=" * (-len(token) % 4)
        try:
            value = base64.b64decode(padded, altchars=b"-_", validate=True).decode("utf-8").strip()
        except (binascii.Error, UnicodeError):
            return
        if not value or any(char.isspace() or ord(char) < 32 for char in value):
            return
        title = "" if title.strip() == token else title
        self.add_cloud_file(value, title)
        if self.include_images:
            self.add_original(value, explicit=not self.arca)

    def add_cloud_file(self, value, title=""):
        value = value.strip()
        if not value:
            return
        if value.startswith("//"):
            value = "https:" + value
        elif "://" not in value and not value.startswith(("/", "#")):
            value = "https://" + value
        try:
            host = urllib.parse.urlsplit(value).netloc.lower()
            if host == DRIVE_HOST:
                key, url = drive_page(value)
                provider = "Google Drive"
            elif host in MEGA_HOSTS:
                key, url = mega_page(value)
                provider = "MEGA"
            else:
                return
        except (UpdateError, ValueError):
            return
        previous = self.cloud_files.get(key)
        if previous and not ("?resourcekey=" in url and "?resourcekey=" not in previous.url):
            return
        label = "" if CLOUD_URL.search(title) else " ".join(title.split())[:60]
        name = label or (previous.name if previous else key.rsplit("/", 1)[-1])
        self.cloud_files[key] = CloudFile(url, name, provider)


def community_request(url, hosts, *, post="", byte_range=""):
    validate_url(url, hosts)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RimWorld-Mod-Updater",
               "Accept": "*/*" if post else "text/html", "Accept-Encoding": "identity"}
    if post:
        headers["Referer"] = post
    if byte_range:
        headers["Range"] = byte_range
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.build_opener(AllowedRedirect(hosts)).open(req, timeout=12)


def archive_signature(data, *, at_end, total):
    match = EXTERNAL_ARCHIVE_SIGNATURE.search(data)
    if match:
        return EXTERNAL_ARCHIVE_TYPES[match.group()]
    for match in re.finditer(b"PK\x03\x04", data):
        offset = match.start()
        if offset + 30 > len(data):
            break
        version, _, method = struct.unpack_from("<3H", data, offset + 4)
        name_length, _ = struct.unpack_from("<2H", data, offset + 26)
        name = data[offset + 30:offset + 30 + name_length]
        if 10 <= version <= 63 and method in {0, 8, 9, 12, 14, 20, 93, 95, 98, 99} and (
                0 < name_length == len(name) <= 4096 and b"\0" not in name):
            return "ZIP"
    if at_end:
        offset = data.rfind(b"PK\x05\x06")
        if offset >= 0 and offset + 22 <= len(data):
            _, disk, central_disk, entries, count, central_size, central_offset, comment = struct.unpack_from(
                "<4s4H2IH", data, offset)
            if (not disk and not central_disk and entries == count and count > 0
                    and central_size <= total and central_offset <= total and offset + 22 + comment == len(data)):
                return "ZIP"
    return ""


def sample(original, post, byte_range, limit):
    with community_request(original.url, image_hosts(post), post=post, byte_range=byte_range) as response:
        redirected = response.geturl()
        if not is_original_response(redirected, post):
            raise UpdateError(tr("서버가 원본 이미지 주소를 변경했습니다."))
        header = BYTE_RANGE.fullmatch(response.headers.get("Content-Range", ""))
        if response.status == 206 and not header:
            raise UpdateError(tr("원본 이미지의 부분 응답을 확인할 수 없습니다."))
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise UpdateError(tr("원본 이미지의 바이트를 읽을 수 없습니다."))
        data = response.read(limit + 1)
        if not header:
            return data, 0, len(data) if len(data) <= limit else None
        start, end, total = map(int, header.groups())
        if not start <= end < total or len(data) != end - start + 1 or len(data) > limit:
            raise UpdateError(tr("원본 이미지의 부분 응답 길이가 올바르지 않습니다."))
        return data, start, total


def classify(original, post):
    try:
        head, start, total = sample(original, post, f"bytes=0-{HEAD_BYTES - 1}", HEAD_BYTES)
        if start or (total is not None and total > MAX_DOWNLOAD):
            return ""
        whole = len(head) == total
        kind = archive_signature(head, at_end=whole, total=total or 0)
        if kind or whole:
            return kind
        if total is None:
            return "unknown"
        tail, start, end_total = sample(original, post, f"bytes=-{TAIL_BYTES}", TAIL_BYTES)
        if end_total != total or start + len(tail) != total:
            return "unknown"
        kind = archive_signature(tail, at_end=True, total=total)
        return kind or ("unknown" if start > len(head) else "")
    except (UpdateError, OSError, ValueError):
        return "unknown"


def read_post(value):
    repo, post = community_page(value)
    hosts = ARCA_POST_HOSTS if repo.startswith("arca.live/") else DC_POST_HOSTS
    try:
        with community_request(post, hosts) as response:
            final_repo, final_post = community_page(response.geturl())
            if final_repo != repo:
                raise UpdateError(tr("등록한 게시글과 다른 페이지가 열렸습니다."))
            html = response.read(API_LIMIT + 1)
    except urllib.error.HTTPError as error:
        raise UpdateError(tr('게시글 다운로드 목록을 불러올 수 없습니다 (HTTP {0}).', error.code)) from error
    except OSError as error:
        raise UpdateError(tr("게시글을 불러오지 못했습니다.")) from error
    if len(html) > API_LIMIT:
        raise UpdateError(tr("게시글이 너무 커서 다운로드 목록을 읽을 수 없습니다."))
    return final_post, html.decode("utf-8", errors="replace")


def find_originals(value, progress):
    post, html = read_post(value)
    return scan_originals(post, html, progress)


def find_cloud_files(value):
    post, html = read_post(value)
    parser = parse_post(post, html, include_images=False)
    if not parser.found_body:
        raise UpdateError(tr("게시글 본문을 확인할 수 없습니다."))
    return tuple(parser.cloud_files.values())


def find_browser_originals(value, progress):
    repo, post = community_page(value)
    base = account_folder("Community")
    base.mkdir(parents=True, exist_ok=True)
    progress(tr("브라우저에서 게시글이 보이면 [이 게시글에서 파일 찾기]를 누르세요."))
    with update_lock(base):
        result = show_loverslab_window(base / "WebView2", post, mode="community")
    if result is None:
        return None
    try:
        page = json.loads(result)
        final_repo, final_post = community_page(page["url"])
        html = page["html"]
    except (KeyError, TypeError, ValueError, UpdateError) as error:
        raise UpdateError(tr("브라우저에서 게시글 정보를 읽지 못했습니다.")) from error
    if final_repo != repo or not isinstance(html, str):
        raise UpdateError(tr("등록한 게시글로 돌아가서 다시 확인하세요."))
    return scan_originals(final_post, html, progress)


def parse_post(post, html, *, include_images=True):
    parser = PostContent(post, include_images=include_images)
    parser.feed(html)
    parser.close()
    return parser


def scan_originals(post, html, progress):
    parser = parse_post(post, html)
    originals = list(parser.originals.values())
    cloud_files = tuple(parser.cloud_files.values())
    if not originals:
        if cloud_files:
            return cloud_files
        raise UpdateError(tr("게시글에서 원본 이미지 또는 MEGA·Google Drive 개별 파일 링크를 찾지 못했습니다."))
    progress(tr('원본 이미지 {0}개의 압축 흔적을 확인하는 중…', len(originals)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        kinds = pool.map(lambda item: classify(item, post), originals)
        return cloud_files + tuple(replace(item, kind=kind) for item, kind in zip(originals, kinds) if kind)


def download_original(value, original, progress):
    host = urllib.parse.urlsplit(value).netloc.lower()
    if host in ARCA_IMAGE_HOSTS:
        # A CDN URL alone does not identify the post's full Referer.
        post = "https://arca.live/"
    elif host == DC_ORIGINAL_HOST:
        post = "https://gall.dcinside.com/"
    else:
        _, post = community_page(value)
    url = original_url(original, post, explicit=True)
    if not url:
        raise UpdateError(tr("이 게시글 사이트의 원본 이미지 주소를 넣어 주세요."))
    if urllib.parse.urlsplit(post).netloc in ARCA_POST_HOSTS:
        expires = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("expires", [""])[0]
        if re.fullmatch(r"[0-9]{1,15}", expires) and int(expires) <= time.time():
            raise UpdateError(tr("아카라이브 원본 주소가 만료됐습니다. 게시글에서 원본을 다시 열고 새 주소를 입력하세요."))
    downloads = account_folder("Community") / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="Ready-", dir=downloads))
    target = folder / "original.jpg"
    try:
        progress(tr("선택한 원본 이미지를 내려받는 중…"))
        with community_request(url, image_hosts(post), post=post) as response:
            if response.status != 200 or not is_original_response(response.geturl(), post):
                raise UpdateError(tr("서버가 원본 이미지 대신 다른 응답을 보냈습니다."))
            content_type = response.headers.get("Content-Type", "").lower()
            if content_type.startswith(("text/", "application/json")):
                raise UpdateError(tr("원본 이미지 대신 안내 페이지가 열렸습니다."))
            attachment = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("f_no", [""])[0]
            name = response.headers.get_filename() or attachment
            if (safe_folder_name(name) and len(name.encode("utf-16-le")) <= 200
                    and Path(name).suffix.lower() in IMAGE_ARCHIVE_SUFFIXES):
                target = folder / name
            copy_archive(response, target, progress=progress)
        if not zipfile.is_zipfile(target) and embedded_archive_header(target)[0] is None:
            raise UpdateError(tr("받은 원본에 ZIP, 7z 또는 RAR 압축 데이터를 찾지 못했습니다."))
        return target
    except (UpdateError, OSError, ValueError) as error:
        with suppress(OSError):
            target.unlink(missing_ok=True)
            folder.rmdir()
        if isinstance(error, urllib.error.HTTPError):
            raise UpdateError(tr('원본 이미지 다운로드 실패 (HTTP {0}). 게시글에서 최신 원본 주소를 확인하세요.', error.code)) from error
        if isinstance(error, OSError):
            raise UpdateError(tr("원본 이미지를 저장하지 못했습니다.")) from error
        raise
