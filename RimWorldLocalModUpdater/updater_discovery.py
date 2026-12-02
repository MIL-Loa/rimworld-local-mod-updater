"""Find a registered source for a locally installed RimWorld mod."""
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from urllib.parse import quote, urlencode, urlsplit

from updater_core import (
    DRIVE_HOST, GITEA_HOSTS, GITLAB_HOSTS, LOVERSLAB_HOSTS, MAX_XML, MEGA_HOSTS,
    UpdateError, api_json, drive_page, loverslab_page, mega_page, parse_about,
    repo_slug, repository_key, repository_url, request,
)
from updater_i18n import tr

SEARCH_HOSTS = ("github.com", "gitlab.com", "gitgud.io")
GIT_HOSTS = {"github.com"} | GITLAB_HOSTS | GITEA_HOSTS


@dataclass(frozen=True)
class SourceCandidate:
    repo: str
    url: str
    evidence: str
    score: int = 0


def candidate(value, evidence, *, git_host=None):
    if not isinstance(value, str) or not value.strip() or len(value) > 1600:
        return None
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        host = parts.netloc.lower()
        if parts.scheme != "https":
            return None
        if git_host and host != git_host:
            return None
        if host in LOVERSLAB_HOSTS:
            repo, url = loverslab_page(value)
        elif host == DRIVE_HOST:
            repo, url = drive_page(value)
        elif host in MEGA_HOSTS:
            repo, url = mega_page(value)
        elif host.removeprefix("www.") in GIT_HOSTS:
            repo = repo_slug(value)
            url = repository_url(repo)
        else:
            return None
        return SourceCandidate(repo, url, evidence)
    except (ValueError, UpdateError):
        return None


def local_sources(mod, blocked):
    sources = {}
    repo = mod.marker.get("repo")
    if isinstance(repo, str):
        source_url = repo if "://" in repo else repository_url(repo)
        found = candidate(source_url, tr("업데이터 설치 기록"))
        if found and repository_key(found.repo) not in blocked:
            sources[repository_key(found.repo)] = found
    for url in mod.source_urls:
        found = candidate(url, tr("모드 About.xml"))
        if found and (key := repository_key(found.repo)) not in blocked:
            # An embedded share link can carry a download key that the marker lacks.
            if key not in sources or "?resourcekey=" in found.url:
                sources[key] = found
    return tuple(sources.values())


def normalized(value):
    return "".join(char for char in value.casefold() if char.isalnum())


def name_terms(value):
    value = re.sub(r"\[(?:v?\d+(?:\.\d+)*|rimworld[^\]]*)\]", " ", value, flags=re.I)
    return [part for part in re.findall(r"[^\W_]+", value) if any(char.isalpha() for char in part)]


def score_result(target, package_tail, terms, title, slug):
    result_names = {normalized(title), normalized(slug)}
    if target and target in result_names:
        return 10
    if len(package_tail) >= 4 and package_tail in result_names:
        return 8
    if len(target) >= 5 and any(target in name for name in result_names):
        return 6
    if len(terms) >= 2 and any(all(term in name for term in terms) for name in result_names):
        return 4
    return 0


def search_host(host, mod, blocked):
    words = name_terms(mod.name)
    title = " ".join(words)[:100]
    tail = mod.package_id.rsplit(".", 1)[-1]
    target, package_tail = normalized(mod.name), normalized(tail)
    terms = {normalized(term) for term in words if len(term) >= 3}
    queries = dict.fromkeys(filter(None, (title, " ".join(name_terms(tail))[:60])))
    for query in queries:
        if len(query) < 3:
            continue
        if host == "github.com":
            path = urlencode({"q": query + " RimWorld in:name,description", "per_page": 12})
            data = api_json(f"search/repositories?{path}")
            projects = data.get("items", ()) if isinstance(data, dict) else ()
        else:
            path = urlencode({"search": query, "visibility": "public", "simple": "true", "per_page": 12})
            data = api_json(f"api/v4/projects?{path}", host=host)
            projects = data if isinstance(data, list) else ()

        matches = []
        for item in projects:
            if not isinstance(item, dict):
                continue
            url = item.get("html_url") if host == "github.com" else item.get("web_url")
            found = candidate(url, tr("이름 일치 · packageId 미확인"), git_host=host)
            if found and repository_key(found.repo) not in blocked:
                score = score_result(target, package_tail, terms, str(item.get("name") or ""),
                                     found.repo.rsplit("/", 1)[-1])
                if score:
                    matches.append(replace(found, score=score))
        if matches:
            return matches
    return []


def check_package(found, package_id):
    url = urlsplit(found.url)
    host = url.netloc
    path = url.path.lstrip("/")
    if host == "github.com":
        endpoint = f"https://api.github.com/repos/{path}/contents/About/About.xml"
        accept, hosts = "application/vnd.github.raw+json", {"api.github.com"}
    else:
        project = quote(path, safe="")
        endpoint = f"https://{host}/api/v4/projects/{project}/repository/files/About%2FAbout.xml/raw?ref=HEAD"
        accept, hosts = "application/octet-stream", {host}
    try:
        with request(endpoint, accept, hosts) as reply:
            info = parse_about(reply.read(MAX_XML + 1))
    except (OSError, UpdateError, ValueError):
        return found
    if info.package_id != package_id:
        return None
    return replace(found, evidence=tr("packageId 일치"), score=found.score + 20)


def discover_sources(mod, blocked, progress, *, search_public=False):
    local = local_sources(mod, blocked)
    if local and not search_public:
        return local, ()

    progress(tr("GitHub·GitLab·GitGud 공개 저장소를 검색하는 중…"))
    matches = {}
    failed = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {host: pool.submit(search_host, host, mod, blocked) for host in SEARCH_HOSTS}
        for host, job in jobs.items():
            try:
                for found in job.result():
                    key = repository_key(found.repo)
                    if key not in matches or found.score > matches[key].score:
                        matches[key] = found
            except (OSError, UpdateError, ValueError):
                failed.append(host)

        progress(tr("후보 저장소의 모드 식별자를 확인하는 중…"))
        ranked = sorted(matches.values(), key=lambda hit: (-hit.score, hit.url))[:8]
        verified = pool.map(lambda hit: check_package(hit, mod.package_id), ranked)
        confirmed = sorted((found for found in verified if found), key=lambda hit: (-hit.score, hit.url))
    exact = [found for found in confirmed if found.evidence == tr("packageId 일치")]
    return tuple(exact or confirmed), tuple(failed)
