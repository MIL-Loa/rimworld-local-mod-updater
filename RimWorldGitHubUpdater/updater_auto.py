"""Opt-in discovery. Models supply short search terms, never download targets."""
import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import replace
from urllib.parse import urlsplit

from updater_catalog import Registration
from updater_cloud_backup import write_atomic
import updater_ai as api
from updater_core import UpdateError
from updater_discovery import SEARCH_HOSTS, check_package, discover_sources, local_sources
from updater_i18n import tr, tx
from updater_tools import read_json

DEFAULT_MODEL = "gpt-6-luna"
BATCH_LIMIT = 10


def package_hash(package_id):
    return hashlib.sha256(package_id.encode()).hexdigest()


def suggest(rows, key, model, svc=api.DEFAULT):
    return api.generate(rows,key,model,svc)


def safe_field(text):
    if re.search(r"(?i)https?:|[/\\@#?=]|sk-[a-zA-Z0-9_-]{10,}", text):
        return ""
    return " ".join(text.split())[:72]


def discover_all(mods, entries, progress, cancel, cache_path, *, model=DEFAULT_MODEL, key="", startup=False, svc=None):
    enabled = bool(key) or svc is not None
    svc = svc or api.DEFAULT
    blocked = {e.key for e in entries}
    linked = {pid for e in entries for pid in e.package_ids}
    counts = Counter(m.package_id for m in mods)
    todo = [m for m in mods if counts[m.package_id] == 1 and m.package_id not in linked]
    cache = read_json(cache_path)
    stamp = int(time.time())
    cache = {k:v for k,v in cache.items() if isinstance(v, list) and len(v)==2 and type(v[0]) is int
             and 0 <= stamp-v[0] < 7*86400 and isinstance(v[1],str)}
    found, pending, notes = [], [], []
    used = 0
    def add(m, result):
        entry = Registration(result.repo, package_id=m.package_id, name=m.name)
        if entry.key not in blocked:
            found.append(entry)
            blocked.add(entry.key)

    def search(m, label):
        results, failures = discover_sources(replace(m, name=label), blocked, lambda _:None, search_public=True)
        exact = [r for r in results if r.evidence == tr("packageId 일치")]
        if len(exact) == 1 and not failures:
            add(m, exact[0])
            return True
        if failures or len(exact)>1:
            notes.append(m.name+" · "+(", ".join(failures) if failures else tx("후보 중복","Multiple matches")))
            return True
        return False

    for n, mod in enumerate(todo, 1):
        if cancel.is_set():
            break
        progress(tx("주소 탐색 {0}/{1} · {2}", "Finding sources {0}/{1} · {2}", n, len(todo), mod.name))
        title, pid = safe_field(mod.name), safe_field(mod.package_id)
        identity = [title,pid,model,enabled]
        if svc != api.DEFAULT:
            identity.append(svc.scope)
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        if startup and fingerprint in cache:
            continue
        refs = local_sources(mod, set())
        if refs:
            if len(refs) == 1 and urlsplit(refs[0].url).hostname in SEARCH_HOSTS:
                result = check_package(refs[0], mod.package_id)
                if result and result.evidence == tr("packageId 일치"):
                    add(mod, result)
                    continue
            notes.append(mod.name+" · "+tx("원본 주소 직접 확인", "Review embedded source"))
            continue
        if not title or not pid or len(mod.package_id)>72:
            continue
        if search(mod, title):
            continue
        if not enabled:
            cache[fingerprint] = [stamp, ""]
        elif fingerprint in cache:
            alias = cache[fingerprint][1]
            if alias and alias.casefold() != title.casefold():
                search(mod, alias)
        elif len(pending)<BATCH_LIMIT:
            pending.append((mod, fingerprint, [title,pid]))
    if enabled and pending and not cancel.is_set():
        progress(tx("AI 검색어 요청 · {0}개", "AI search terms · {0}", len(pending)))
        try:
            aliases, used = suggest([row for _,_,row in pending], key, model, svc)
        except UpdateError as exc:
            notes.append(str(exc))
        else:
            for (_, fingerprint, _), alias in zip(pending, aliases):
                cache[fingerprint] = [stamp, alias]
            for (mod, _, row), alias in zip(pending, aliases):
                if cancel.is_set():
                    break
                if alias and alias.casefold()!=row[0].casefold():
                    search(mod, alias)
    try:
        write_atomic(cache_path, json.dumps(dict(list(cache.items())[-2000:])).encode())
    except OSError:
        notes.append(tx("검색어 저장 실패", "Could not cache terms"))
    return found, len(todo), used, notes
