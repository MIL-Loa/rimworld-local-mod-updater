"""Persistent repository registrations and their local installations."""
import json
import os
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from updater_core import (
    COMMUNITY_HOSTS, COMMUNITY_ORIGINAL_HOSTS, DRIVE_FILE_PREFIX, MEGA_FILE_PREFIX, AccessDenied, ArchiveFormatRejected,
    Asset, Remote, UpdateError, community_original_page, community_page, drive_page,
    ensure_game_closed, find_mods, load_marker, lookup, loverslab_page, mega_page, repo_slug, repository_key,
    repository_url, update,
)
from updater_i18n import tr, tx
from updater_download_progress import DownloadProgress

CONFIG = Path(__file__).resolve().parent / "UserData" / "settings.json"
LEGACY_CONFIG = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "RimWorldGitHubUpdater" / "settings.json"


@dataclass(frozen=True)
class Registration:
    repo: str
    package_id: str = ""
    name: str = ""
    preferred_package_id: str = ""
    asset_name: str = ""
    downloaded_at: str = ""
    remote: Remote | None = None
    source_url: str = ""
    share_status: str = ""
    community_packages: tuple[str, ...] = ()
    pinned: bool = False
    checked_at: str = field(default="", compare=False)

    @property
    def package_ids(self):
        return tuple(dict.fromkeys(package for package in (self.package_id, *self.community_packages) if package))

    @property
    def key(self):
        return repository_key(self.repo)

    @property
    def url(self):
        return self.source_url or repository_url(self.repo)

    @property
    def browser_download(self):
        return self.is_file_share or self.is_loverslab

    @property
    def is_loverslab(self):
        return self.repo.startswith("loverslab.com/files/file/")

    @property
    def is_drive(self):
        return self.repo.startswith(DRIVE_FILE_PREFIX)

    @property
    def is_mega(self):
        return self.repo.startswith(MEGA_FILE_PREFIX)

    @property
    def is_file_share(self):
        return self.is_drive or self.is_mega or self.is_community

    @property
    def is_community(self):
        return self.repo.partition("/")[0] in COMMUNITY_HOSTS or self.is_community_original

    @property
    def is_community_original(self):
        return self.repo.partition("/")[0] in COMMUNITY_ORIGINAL_HOSTS

    @property
    def is_gitgud(self):
        return self.repo.startswith("gitgud.io/")


@dataclass(frozen=True)
class LocalMod:
    folder: Path
    package_id: str
    name: str
    marker: dict
    source_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class BatchResult:
    entry: Registration
    outcome: str
    detail: str = ""
    backup: Path | None = None
    lookup_ok: bool | None = None
    browser_required: bool = False


def load_settings(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", {}
    return settings_from_data(data)


def settings_from_data(data):
    if not isinstance(data, dict):
        return "", {}
    raw = data.get("registrations")
    if not isinstance(raw, list):
        raw = [{"url": data["url"]}] if data.get("url") else []
    entries = {}
    for saved in raw:
        try:
            url = repository_url(saved["repo"]) if "repo" in saved else saved["url"]
            repo = repo_slug(url)
            attributes = {field: saved[field] for field in (
                "package_id", "name", "preferred_package_id", "asset_name", "downloaded_at", "share_status", "checked_at"
            ) if isinstance(saved.get(field), str)}
            entry = Registration(repo, pinned=saved.get("pinned") is True, **attributes)
            stored_packages = saved.get("community_packages")
            if entry.is_community and not entry.is_community_original and isinstance(stored_packages, list):
                entry = replace(entry, community_packages=tuple(dict.fromkeys(
                    package for package in stored_packages if isinstance(package, str) and package
                )))
            if entry.browser_download:
                try:
                    if entry.is_community_original:
                        parser = community_original_page
                    elif entry.is_community:
                        parser = community_page
                    else:
                        parser = drive_page if entry.is_drive else mega_page if entry.is_mega else loverslab_page
                    page_repo, page_url = parser(saved.get("source_url") or url)
                    if page_repo == repo:
                        entry = replace(entry, source_url=page_url)
                except (AttributeError, TypeError, ValueError, UpdateError):
                    pass
            cached = saved.get("remote")
            if cached:
                try:
                    version = cached.get("version", "")
                    remote = Remote(cached["repo"], cached["label"], cached["date"],
                                    tuple(Asset(**asset) for asset in cached["assets"]),
                                    version if isinstance(version, str) else "")
                    entry = replace(entry, remote=remote)
                except (KeyError, TypeError):
                    pass
            entries[entry.key] = entry
        except (KeyError, TypeError, AttributeError, ValueError, UpdateError):
            continue
    return data.get("mods") if isinstance(data.get("mods"), str) else "", entries


def save_settings(path, mods, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", prefix="settings-", suffix=".tmp",
                            dir=path.parent, delete=False) as file:
        staging = Path(file.name)
        try:
            json.dump({"mods": mods, "registrations": [asdict(row) for row in entries.values()]},
                      file, ensure_ascii=False, indent=2)
        except (OSError, TypeError):
            file.close()
            staging.unlink(missing_ok=True)
            raise
    try:
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def migrate_settings(path, previous):
    if not path.exists() and previous.is_file():
        mods, entries = load_settings(previous)
        save_settings(path, mods, entries)


def scan_local(root):
    return sorted((LocalMod(folder, info.package_id, info.name, load_marker(folder), info.source_urls)
                   for folder, info in find_mods(root)),
                  key=lambda mod: (mod.name.casefold(), mod.folder.name.casefold()))


def local_index(local):
    index = {}
    for mod in local:
        index.setdefault(mod.package_id, []).append(mod)
    return index


def direct_asset(entry, remote):
    named = [item for item in remote.assets if item.name == entry.asset_name]
    if len(named) == 1:
        return named[0]
    if len(remote.assets) == 1:
        return remote.assets[0]
    return None


def package_options(candidates, preferred, installed_ids):
    options = {info.package_id: info for info in candidates}
    if preferred:
        if preferred not in options:
            raise UpdateError(tr('선택한 압축 파일에 연결할 packageId가 없습니다. {0}', preferred))
        return (options[preferred],)
    matching = [info for package, info in options.items() if package in installed_ids]
    return tuple(matching or options.values())


def entry_repos(entry):
    repos = {entry.key}
    if entry.remote:
        repos.add(repository_key(entry.remote.repo))
    return repos


def restore_links(entry, local):
    repos = entry_repos(entry)
    from_repo = [mod for mod in local if repository_key(str(mod.marker.get("repo", ""))) in repos]
    return restore_from_repo(entry, from_repo)


def restore_entries(entries, local):
    by_repo = {}
    for index, mod in enumerate(local):
        repo = repository_key(str(mod.marker.get("repo", "")))
        by_repo.setdefault(repo, []).append((index, mod))

    for entry in entries:
        matches = [item for repo in entry_repos(entry) for item in by_repo.get(repo, ())]
        # Keep the local scan's order when the registered repository has an alias.
        matches.sort(key=lambda item: item[0])
        yield entry.key, restore_from_repo(entry, [mod for _, mod in matches])


def restore_from_repo(entry, from_repo):
    if entry.is_community and not entry.is_community_original:
        available = tuple(dict.fromkeys(mod.package_id for mod in from_repo))
        if len(available) > 1 or entry.community_packages:
            entry = replace(entry, community_packages=tuple(dict.fromkeys((*entry.package_ids, *available))))
    preferred = entry.package_id or entry.preferred_package_id
    if not preferred and entry.community_packages:
        preferred = entry.community_packages[0]
    if preferred:
        from_repo = [mod for mod in from_repo if mod.package_id == preferred]
    packages = {mod.package_id: mod.name for mod in from_repo}
    if len(packages) != 1:
        return entry
    package, name = next(iter(packages.items()))
    dates = [entry.downloaded_at] if entry.downloaded_at else []
    dates.extend(mod.marker.get("downloaded_at") for mod in from_repo)
    source_assets = {asset for mod in from_repo if isinstance(asset := mod.marker.get("asset"), str) and asset}
    asset_name = entry.asset_name or (next(iter(source_assets)) if len(source_assets) == 1 else "")
    return replace(entry, package_id=package, name=entry.name or name, asset_name=asset_name,
                   downloaded_at=most_recent(dates))


def is_current(entry, local, asset):
    return bool(asset and local.marker.get("key") == asset.key
                and repository_key(str(local.marker.get("repo", ""))) in entry_repos(entry))


def most_recent(dates):
    dated = []
    for value in dates:
        if not isinstance(value, str):
            continue
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if instant.utcoffset() is not None:
            dated.append((instant, value))
    return max(dated, default=(None, ""))[1]


def latest_date(entry):
    if not entry.remote:
        return ""
    asset = direct_asset(entry, entry.remote)
    return most_recent([entry.remote.date, asset.date if asset else ""])


def row_action_state(entry, installed, root_read, *, browser_fallback=False):
    if entry.is_loverslab and root_read:
        return tr("자동 다운로드 및 적용"), len(installed) <= 1
    if entry.is_community and not entry.is_community_original:
        return tr("다운로드 및 적용"), True
    if entry.is_file_share:
        return tr("다운로드 및 적용"), len(installed) <= 1
    browser = entry.browser_download or browser_fallback
    if not entry.package_id:
        return (tr("브라우저 / 파일 적용") if browser else tr("연결 확인")), True
    if not root_read:
        return (tr("브라우저 / 파일 적용"), True) if browser else (tr("Mods 폴더 선택 필요"), False)
    if browser_fallback:
        return tr("브라우저 / 파일 적용"), len(installed) <= 1
    label = tr("다운로드 및 업데이트") if installed else tr("다운로드 및 설치")
    return label, len(installed) <= 1


def needs_browser_archive(entry, error):
    return isinstance(error, ArchiveFormatRejected) or (entry.is_gitgud and isinstance(error, AccessDenied))


def link_status(entry, installed, root_read):
    if not entry.package_id:
        return tr("연결 확인 필요")
    if not root_read:
        return tr("Mods 폴더 확인 필요")
    if not installed:
        return tr("설치본 없음")
    if len(installed) > 1:
        return tr("설치본 중복")
    marker = installed[0].marker
    key = marker.get("key")
    asset = direct_asset(entry, entry.remote) if entry.remote else None
    if is_current(entry, installed[0], asset):
        return tr("최신 배포 설치됨")
    if not key or repository_key(str(marker.get("repo", ""))) not in entry_repos(entry):
        return tr("설치됨 · 버전 기록 없음")
    if entry.is_loverslab:
        latest = latest_date(entry)
        installed_date = marker.get("date")
        baseline = most_recent([installed_date]) or most_recent([marker.get("downloaded_at")])
        if latest and baseline:
            remote_time = datetime.fromisoformat(latest.replace("Z", "+00:00"))
            local_time = datetime.fromisoformat(baseline.replace("Z", "+00:00"))
            if remote_time > local_time:
                return tr("업데이트 가능")
            if most_recent([installed_date]):
                return tr("최신 배포 설치됨")
            return tr("설치됨 · 설치 이후 변경 없음")
        return tr("설치됨 · 배포 날짜 미확인")
    if isinstance(key, str) and key.startswith("zip:"):
        if not entry.browser_download:
            return tx("설치됨 · 버전 재연결 필요", "Installed · relink version")
        return tr("설치됨")
    return tr("업데이트 가능") if asset else tr("설치됨")


class BatchCancelled(UpdateError):
    pass


def batch_install(root, entries, progress, *, local=None, all_entries=None, cancel=None, report=None):
    ensure_game_closed()
    installed = local_index(scan_local(root) if local is None else local)
    packages = Counter(entry.package_id for entry in (all_entries or entries) if entry.package_id and not entry.browser_download)
    results = []
    for index, entry in enumerate(entries, start=1):
        if cancel and cancel.is_set():
            break
        heading = tr('일괄 작업 ({0}/{1}) · {2}', index, len(entries), entry.name or entry.repo)
        if index > 1:
            progress(DownloadProgress(None))
        progress(tr('{0} · 배포 확인', heading))

        def update_progress(stage):
            if cancel and cancel.is_set():
                raise BatchCancelled()
            progress(stage if isinstance(stage, DownloadProgress) else f"{heading} · {stage}")

        copies = installed.get(entry.package_id, [])
        results.append(batch_install_entry(root, entry, copies, packages[entry.package_id], update_progress))
        if report:
            report(index, len(entries))
    return results


def batch_install_entry(root, entry, installed, registrations, progress):
    if entry.pinned:
        return BatchResult(entry, tx("고정", "Pinned"))
    if entry.browser_download:
        return BatchResult(entry, tr("건너뜀"), tr("해당 행의 버튼에서 개별 다운로드하거나 파일을 선택하세요."))
    if not entry.package_id:
        return BatchResult(entry, tr("건너뜀"), tr("먼저 연결 확인으로 이 주소의 모드를 확인하세요."))
    if len(installed) > 1 or registrations > 1:
        return BatchResult(entry, tr("건너뜀"), tr("같은 packageId의 설치본 또는 등록 주소가 여러 개입니다."))

    try:
        remote = lookup(entry.url)
    except Exception as exc:
        return BatchResult(entry, tr("실패"), str(exc) or type(exc).__name__, lookup_ok=False)

    entry = replace(entry, remote=remote, checked_at=datetime.now().astimezone().isoformat())
    asset = direct_asset(entry, remote)
    if asset is None:
        return BatchResult(entry, tr("건너뜀"), tr("행의 버튼에서 사용할 배포 파일을 선택하세요."), lookup_ok=True)
    if installed:
        status = link_status(entry, installed, True)
        if status == tr("최신 배포 설치됨"):
            return BatchResult(entry, tr("최신"), lookup_ok=True)
        if (str(installed[0].marker.get("key","")).startswith("zip:")
                and repository_key(str(installed[0].marker.get("repo",""))) in entry_repos(entry)):
            try:
                diff = update(str(root),remote,asset,progress,expected_package_id=entry.package_id,
                              preview=True,relink=True)
                if not any(diff):
                    return BatchResult(replace(entry,asset_name=asset.name),tr("최신"),lookup_ok=True)
                return BatchResult(entry,tr("건너뜀"),tx("수동 설치본과 배포본이 다릅니다. 주소 메뉴에서 원본 비교·재설치를 선택하세요.",
                           "Manual copy differs. Use Compare and reinstall."),lookup_ok=True)
            except BatchCancelled:
                return BatchResult(entry,tr("취소"),lookup_ok=True)
            except Exception as exc:
                return BatchResult(entry,tr("실패"),str(exc),lookup_ok=True,browser_required=needs_browser_archive(entry,exc))
        if status != tr("업데이트 가능"):
            return BatchResult(entry, tr("건너뜀"), tr("설치본의 배포 버전을 확인할 수 없습니다."), lookup_ok=True)

    try:
        _, backup = update(str(root), remote, asset, progress, expected_package_id=entry.package_id,
                           install_new=not installed)
    except BatchCancelled:
        return BatchResult(entry, tr("취소"), lookup_ok=True)
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        browser_required = needs_browser_archive(entry, exc)
        if browser_required:
            detail += tr(" 해당 행에서 [브라우저 / 파일 적용]을 이용하세요.")
        return BatchResult(entry, tr("실패"), detail, lookup_ok=True, browser_required=browser_required)

    outcome = (tr("업데이트") if backup else tr("최신")) if installed else tr("설치")
    return BatchResult(replace(entry, asset_name=asset.name), outcome, backup=backup, lookup_ok=True)
