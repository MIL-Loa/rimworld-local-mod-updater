"""Read public LoversLab file metadata. The user's browser handles downloads."""
import json
import urllib.error
from datetime import datetime, timezone
from html.parser import HTMLParser

from updater_core import API_LIMIT, LOVERSLAB_HOSTS, Remote, UpdateError, loverslab_page, request
from updater_i18n import tr

UPDATED_FIELDS = {"article:modified_time", "og:updated_time", "datemodified", "last-modified", "dc.date.modified"}
UPDATED_LABELS = {"updated", "last updated", "updated on"}


def normalized_date(value):
    if not isinstance(value, str):
        return ""
    try:
        time = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    if time.utcoffset() is None:
        if len(value.strip()) != 10:
            return ""
        time = time.replace(tzinfo=timezone.utc)
    return time.isoformat()


def structured_date(data):
    if isinstance(data, list):
        for item in data:
            date = structured_date(item)
            if date:
                return date
    elif isinstance(data, dict) and "@type" in data:
        types = data["@type"]
        if isinstance(types, str):
            types = [types]
        if isinstance(types, list) and any(kind in (
            "WebPage", "ItemPage", "SoftwareApplication", "Product", "CreativeWork", "DigitalDocument"
        ) for kind in types):
            main = data.get("mainEntity")
            if isinstance(main, dict):
                date = normalized_date(main.get("dateModified"))
                if date:
                    return date
            return normalized_date(data.get("dateModified"))
    elif isinstance(data, dict) and "@graph" in data:
        return structured_date(data["@graph"])
    return ""


class FilePageMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.updated = ""
        self.meta_date = ""
        self.json_date = ""
        self.title = ""
        self.version = ""
        self.version_text = False
        self.previous_text = ""
        self.structured = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        field = (values.get("property") or values.get("name") or values.get("itemprop") or "").casefold()
        if field in {"softwareversion", "version", "og:version"} and not self.version:
            self.version = " ".join((values.get("content") or "").split())[:80]
            self.version_text = not self.version and tag != "meta"
        if tag == "script" and values.get("type") == "application/ld+json":
            self.structured = []
        elif tag == "meta":
            if field in UPDATED_FIELDS and not self.meta_date:
                self.meta_date = normalized_date(values.get("content"))
            elif field == "og:title" and not self.title:
                self.title = " ".join((values.get("content") or "").split())
        elif tag == "time" and not self.updated:
            field = (values.get("itemprop") or "").casefold()
            if self.previous_text in UPDATED_LABELS or field == "datemodified":
                self.updated = normalized_date(values.get("datetime"))

    def handle_data(self, data):
        if self.structured is not None:
            self.structured.append(data)
        elif data.strip():
            if self.version_text and not self.version:
                self.version = " ".join(data.split())[:80]
            self.previous_text = " ".join(data.strip().rstrip(":").split()).casefold()

    def handle_endtag(self, tag):
        self.version_text = False
        if tag == "script" and self.structured is not None:
            if not self.json_date:
                try:
                    self.json_date = structured_date(json.loads("".join(self.structured)))
                except (ValueError, RecursionError):
                    pass
            self.structured = None


def lookup_loverslab(value):
    repo, url = loverslab_page(value)
    try:
        with request(url, "text/html", LOVERSLAB_HOSTS) as response:
            try:
                final_repo, _ = loverslab_page(response.geturl())
            except UpdateError as exc:
                raise UpdateError(tr("LoversLab 파일 페이지를 읽을 수 없습니다. 브라우저에서 주소를 열어 보세요.")) from exc
            if final_repo != repo:
                raise UpdateError(tr("LoversLab에서 다른 파일 페이지로 이동했습니다."))
            data = response.read(API_LIMIT + 1)
    except urllib.error.HTTPError as exc:
        raise UpdateError(
            tr('LoversLab 페이지의 날짜를 확인할 수 없습니다 (HTTP {0}). 브라우저로 파일을 받을 수 있습니다.', exc.code)
        ) from exc
    except OSError as exc:
        raise UpdateError(tr("LoversLab 페이지에 연결하지 못했습니다. 브라우저에서 주소를 열어 보세요.")) from exc
    if len(data) > API_LIMIT:
        raise UpdateError(tr("LoversLab 파일 페이지가 너무 커서 날짜를 읽을 수 없습니다."))
    return parse_loverslab_page(repo, data.decode("utf-8", errors="replace"))


def parse_loverslab_page(repo, html):
    metadata = FilePageMetadata()
    metadata.feed(html)
    metadata.close()
    date = metadata.updated or metadata.json_date or metadata.meta_date
    if not date:
        raise UpdateError(tr("LoversLab 페이지에서 업데이트 날짜를 읽지 못했습니다. 브라우저에서 확인하세요."))
    return Remote(repo, metadata.title[:160] or "LoversLab", date, (), metadata.version)
