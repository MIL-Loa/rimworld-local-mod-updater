"""Main-window action states. The tests run without a display."""
import runpy
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from updater_catalog import Registration

App = runpy.run_path(str(Path(__file__).resolve().parents[1] / "updater.pyw"))["UpdaterApp"]
UNAVAILABLE = App.failed_checks.__globals__["UNAVAILABLE"]


class ToolbarTests(unittest.TestCase):
    def setUp(self):
        app = self.app = App.__new__(App)
        self.first = Registration("test/first", "test.first")
        self.second = Registration("test/second", "test.second")
        app.entries = {item.key: item for item in (self.first, self.second)}
        app.visible_keys = {self.first.key}
        app.root_path = Path(".")
        app.busy = False
        app.checks = {}
        app.lookup_errors = set()
        app.retry_keys = set()
        app.select_button = Mock()
        app.retry_batch_button = Mock()
        app.retry_checks_button = Mock()
        app.refresh_dates = Mock()
        app.install_batch = Mock()

    def states(self):
        self.app.update_registry_actions()
        return tuple(b.configure.call_args.kwargs["state"] for b in
                     (self.app.select_button, self.app.retry_checks_button, self.app.retry_batch_button))

    def test_only_selectable_visible_mods(self):
        self.assertEqual(self.states(), ("normal", "disabled", "disabled"))
        self.app.checks[self.first.package_id] = True
        self.assertEqual(self.states()[0], "disabled")
        self.app.visible_keys = {self.second.key}
        self.assertEqual(self.states()[0], "normal")
        self.app.visible_keys.clear()
        self.assertEqual(self.states()[0], "disabled")

    def test_retry_counts_and_targets_include_filtered_entries(self):
        a = self.app
        a.lookup_errors.update((self.second.key, "deleted/old"))
        a.entries[self.second.key] = replace(self.second, share_status=UNAVAILABLE)
        self.assertEqual(self.states(), ("normal", "normal", "disabled"))
        self.assertTrue(a.retry_checks_button.configure.call_args.kwargs["text"].endswith("(1)"))
        a.retry_checks()
        a.refresh_dates.assert_called_once_with({self.second.key})
        a.retry_keys.add(self.first.key)
        self.assertEqual(self.states(), ("normal", "normal", "normal"))
        a.retry_batch()
        a.install_batch.assert_called_once_with({self.first.key})

    def test_busy_and_no_mods_folder(self):
        a = self.app
        a.retry_keys.add(self.first.key)
        a.lookup_errors.add(self.first.key)
        a.busy = True
        self.assertEqual(self.states(), ("disabled",) * 3)
        a.busy = False
        a.root_path = None
        self.assertEqual(self.states(), ("disabled", "normal", "disabled"))
