"""Selection status must agree with the installer, including ambiguous local copies."""
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from updater_catalog import Registration, LocalMod, link_status
from updater_core import Asset, Remote
from updater_i18n import get_language, use_language
from updater_selection import eligible, rows_for, version


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(use_language, get_language())
        use_language("ko")
        self.app = SimpleNamespace(entries={}, checks={}, local_by_package={}, root_path=Path("."),
                                   registry_status=link_status, pending_heads=set(), lookup_errors=set())
        self.new = "commit:" + "a"*40
        self.old = "commit:" + "b"*40

    def add(self, name, marker=None):
        repo = "example/" + name
        remote = Remote(repo, "브랜치 master", "", (Asset("archive", "", self.new),))
        entry = Registration(repo, "test." + name, name, remote=remote)
        self.app.entries[entry.key] = entry
        if marker is not None:
            data = {"repo": repo, "key": marker}
            self.app.local_by_package[entry.package_id] = [LocalMod(Path(name), entry.package_id, name, data)]
        return entry

    def rows(self):
        return rows_for(self.app, self.app.entries)

    def test_update_first_and_commit_comparison(self):
        self.add("current", self.new)
        self.add("missing")
        self.add("older", self.old)
        for language in ("ko", "en"):
            use_language(language)
            rows = self.rows()
            self.assertEqual([r.kind for r in rows], ["update", "missing", "current"])
            self.assertEqual((rows[0].installed, rows[0].latest), ("bbbbbbbb", "aaaaaaaa"))
            self.assertEqual(rows[1].installed, "—")

    def test_do_not_trust_stale_results(self):
        self.app.lookup_errors.add(self.add("error", self.new).key)
        self.app.pending_heads.add(self.add("checking", self.old).key)
        self.assertEqual({r.status for r in self.rows()}, {"조회 실패", "확인 중"})
        self.assertTrue(all(r.kind == "unknown" and r.latest == "—" for r in self.rows()))

    def test_unknown_version_and_manual_zip(self):
        self.add("manual", "zip:abc")
        self.add("unknown", "")
        self.assertEqual({r.status for r in self.rows()}, {"버전 미확인", "재연결 필요"})
        self.assertTrue(all(r.kind == "unknown" for r in self.rows()))

    def test_duplicates_are_blocked(self):
        first = self.add("first", self.old)
        self.app.local_by_package[first.package_id] *= 2
        second = self.add("second")
        duplicate = replace(second, repo="other/second")
        self.app.entries[duplicate.key] = duplicate
        self.assertEqual([r.kind for r in self.rows()], ["blocked"] * 3)

    def test_respects_filtered_view_and_protection(self):
        ok = self.add("ok")
        hidden = self.add("hidden")
        pinned = replace(self.add("pin"), pinned=True)
        changed = self.add("changed")
        browser = Registration("loverslab.com/files/file/123-demo", "test.browser")
        unlinked = Registration("example/unlinked")
        entries = (ok, hidden, pinned, changed, browser, unlinked)
        visible = {e.key for e in entries} - {hidden.key}
        self.assertEqual(eligible(entries, visible, {changed.package_id}), (ok.key,))

    def test_release_versions(self):
        self.assertEqual(version("asset:1", "정식 릴리스 v1.2.0"), "v1.2.0")
        self.assertEqual(version("tag:3", "태그 v3"), "v3")
