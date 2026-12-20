"""Read-only diagnostics, explicit repository comparisons and local backup retention."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, quote, urlencode
import json
import re
import xml.etree.ElementTree as ET

from updater_core import (MAX_XML, GITLAB_HOSTS, UpdateError, api_json, find_mods,
                          io_path, is_link, list_backups, mods_root, parse_about,
                          read_backup, repository_key, tree_files, delete_tree, update_lock, BACKUPS)
from updater_catalog import direct_asset, entry_repos
from updater_i18n import tx


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path):
    try:
        if is_link(path) or path.stat().st_size > 1024 * 1024:
            return {}
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def retention_plan(backups, keep, days, when=None):
    cutoff = (when or datetime.now(timezone.utc)) - timedelta(days=max(1, days))
    counts = Counter()
    result = []
    for item in sorted(backups, key=lambda b: b.saved_at, reverse=True):
        key = item.info.package_id
        counts[key] += 1
        if counts[key] > max(1, keep) and item.saved_at < cutoff:
            result.append(item)
    return result


def backup_stats(path, keep, days):
    backups = list_backups(path)
    sizes = {b.directory: sum(p.stat().st_size for p, _ in tree_files(b.directory)) for b in backups}
    old = retention_plan(backups, keep, days)
    return len(backups), sum(sizes.values()), old, sum(sizes[b.directory] for b in old)


def prune(path, keep, days, approved=None):
    root = mods_root(path)
    store = root.parent / BACKUPS
    if not store.exists() or is_link(store):
        return 0
    count = 0
    with update_lock(store):
        for item in retention_plan(list_backups(path), keep, days):
            if approved is not None and item not in approved:
                continue
            d = item.directory
            # Only complete transactions owned by this updater. Never prune legacy/foreign folders.
            if (d.parent != store or {p.name for p in d.iterdir()} != {"backup.json", "previous"}
                    or read_backup(d) != item or not item.original_folder):
                continue
            for _ in tree_files(d):
                pass
            delete_tree(d, store)
            count += 1
    return count


def game_version(root):
    try:
        with (root.parent / "Version.txt").open("rb") as stream:
            match = re.search(rb"\b(1\.\d+)\b", stream.read(128))
        if match:
            return match[1].decode()
    except OSError:
        pass
    return "1.7"


def compatibility(root, version, progress):
    sources = [(root, "Mods"), (root.parent / "Data", "DLC")]
    if root.parent.parent.name.lower() == "common":
        sources.append((root.parents[2] / "workshop" / "content" / "294100", "Workshop"))
    records = defaultdict(list)
    issues = []
    for base, origin in sources:
        if not base.is_dir() or is_link(base):
            continue
        progress(tx("호환성 검사 · {0}", "Checking compatibility · {0}", origin))
        known = set()
        for folder, info in find_mods(base):
            known.add(folder)
            records[info.package_id].append((folder, info, origin))
        if base == root:
            for folder in base.iterdir():
                if folder not in known and folder.is_dir() and not is_link(folder):
                    issues.append(tx("About.xml 확인 필요 · {0}", "Check About.xml · {0}", folder.name))
    for key, copies in records.items():
        if len(copies) > 1:
            issues.append(tx("중복 · {0} · {1}", "Duplicate · {0} · {1}", key,
                             ", ".join(f"{o}/{f.name}" for f, _, o in copies)))
        for folder, info, source in copies:
            if source == "DLC":
                continue
            title = f"{info.name} ({source})"
            if info.versions and version not in info.versions:
                issues.append(tx("{0} 지원 미표기 · {1}", "No {0} support declared · {1}", version, title))
            with (io_path(folder) / "About" / "About.xml").open("rb") as stream:
                raw = stream.read(MAX_XML + 1)
            parse_about(raw)
            meta = ET.fromstring(raw)
            for tag, suffix, missing in (("modDependencies", "/packageId", True), ("incompatibleWith", "", False)):
                scoped = meta.find(tag + "ByVersion/v" + version)
                parent = scoped if scoped is not None else meta.find(tag)
                if parent is None:
                    continue
                for node in parent.findall("li" + suffix):
                    dep = (node.text or "").strip().casefold()
                    if dep and missing == (dep not in records):
                        label = tx("선행 모드 누락", "Missing dependency") if missing else tx("동시 사용 주의", "Declared conflict")
                        issues.append(f"{label} · {title} → {dep}")
    return issues


def change_text(diff):
    removed, edited, added = diff
    result = []
    for label, names in zip((tx("삭제·누락", "Removed or missing"), tx("변경", "Modified"), tx("추가", "Added")),
                            (removed, edited, added)):
        if names:
            result.append(f"{label} ({len(names)})\n" + "\n".join(names[:300]) + ("\n…" if len(names)>300 else ""))
    return "\n\n".join(result) or tx("파일 일치", "Files match")


def history(entry, local, remote):
    asset = direct_asset(entry, remote)
    old = str(local.marker.get("key", "")) if local else ""
    new = asset.key if asset else ""
    desc = [tx("설치 {0}  →  최신 {1}", "Installed {0}  →  latest {1}",
               old.removeprefix("commit:")[:12] or "?", new.removeprefix("commit:")[:12] or remote.label)]
    parts = urlsplit(entry.url)
    host, path = parts.hostname, parts.path.strip("/")
    if (not local or repository_key(str(local.marker.get("repo", ""))) not in entry_repos(entry)
            or not all(re.fullmatch(r"commit:[a-f0-9]{40,64}", k) for k in (old, new))
            or host not in GITLAB_HOSTS | {"github.com"}):
        return desc + [tx("커밋 비교 정보가 없습니다. 원본 페이지에서 확인하세요.",
                          "Commit comparison unavailable. Check the source page.")]
    if old == new:
        return desc + [tx("동일한 커밋입니다.", "Same commit.")]
    a, b = old[7:], new[7:]
    if host == "github.com":
        query = f"repos/{path}/compare/{a}...{b}"
    else:
        query = f"api/v4/projects/{quote(path, safe='')}/repository/compare?" + urlencode({"from":a,"to":b,"straight":"true"})
    data = api_json(query, host=host)
    for commit in data.get("commits", [])[:100]:
        title = (commit.get("title") or commit.get("commit", {}).get("message") or "?").splitlines()[0]
        desc.append(f"{(commit.get('id') or commit.get('sha') or '')[:8]}  {title[:240]}")
    for file in (data.get("files") or data.get("diffs") or [])[:300]:
        kind = file.get("status") or ("added" if file.get("new_file") else "removed" if file.get("deleted_file")
                                      else "renamed" if file.get("renamed_file") else "modified")
        desc.append(f"{kind} · {file.get('filename') or file.get('new_path') or file.get('old_path')}")
    desc.append(tx("서버 제공 범위에서 최대 커밋 100개, 파일 300개를 표시합니다.",
                   "Shows up to 100 commits and 300 files returned by the server."))
    return desc
