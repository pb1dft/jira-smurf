"""Tests for the budget settings of the configuration and the epic fields."""
import io
import tempfile
from contextlib import redirect_stderr
import unittest

from tests.helpers import js, write_toml

BASE = """
start_date = "2026-01-05"
{extra}
[team]
alice = {{mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}}

[statuses]
"Done" = 1.0

[epics.X-1]
{after}
"""


class BudgetSettingsTest(unittest.TestCase):
    def load(self, extra="", after=""):
        """Load a minimal configuration; extra goes before the first table."""
        with tempfile.TemporaryDirectory() as tmp:
            return js.load_gantt_config(write_toml(tmp, BASE.format(extra=extra, after=after)))

    def test_visual_defaults(self):
        config = self.load()
        self.assertIs(config.visuals["show_trend"], True)
        self.assertIs(config.visuals["show_budget"], True)

    def test_show_trend_must_be_bool(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.load(after="[visuals]\nshow_trend = \"no\"")

    def test_show_budget_can_be_turned_off(self):
        config = self.load(after="[visuals]\nshow_budget = false")
        self.assertIs(config.visuals["show_budget"], False)

    def test_budget_statuses_default_and_custom(self):
        self.assertEqual(self.load().budget_statuses, ("in development",))
        config = self.load(extra='budget_statuses = ["Actief", "In Development"]')
        self.assertEqual(config.budget_statuses, ("actief", "in development"))

    def test_budget_statuses_must_be_list(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.load(extra='budget_statuses = "In Development"')

    def test_budget_statuses_entries_must_be_text(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.load(extra="budget_statuses = [1]")


class FetchEpicsTest(unittest.TestCase):
    def test_fetch_epics_reads_status_and_estimate(self):
        calls = []

        def fake_get(path, params=None):
            calls.append(params)
            return {"issues": [
                {"key": "X-1", "fields": {"summary": "One", "status": {"name": "In Development"},
                                          "timeoriginalestimate": 1980000}},
                {"key": "X-2", "fields": {"summary": "Two"}},
            ]}

        original = js.jira_get
        js.defined_in("jira_get").jira_get = fake_get
        self.addCleanup(setattr, js.defined_in("jira_get"), "jira_get", original)
        epics = js.fetch_epics(["X-1", "X-2"])
        self.assertEqual(epics["X-1"]["status"], "In Development")
        self.assertEqual(epics["X-1"]["original_estimate"], 550.0)
        self.assertEqual(epics["X-2"]["status"], "")
        self.assertIsNone(epics["X-2"]["original_estimate"])
        self.assertIn("timeoriginalestimate", calls[0]["fields"])


if __name__ == "__main__":
    unittest.main()


class IssueKeysInConfigTest(unittest.TestCase):
    TEXT = """
start_date = "2026-01-05"
[team]
alice = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}
[statuses]
"Done" = 1.0
[epics]
"shop-1" = {}
"SHOP-1" = {}
[stories]
" shop-3 " = {depends_on = "shop-2"}
"SHOP-4" = {depends_on = ["SHOP-2", "shop-3"]}
"""

    def test_keys_are_written_as_jira_gives_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = js.load_gantt_config(write_toml(tmp, self.TEXT))
        self.assertEqual(config.epics, ["SHOP-1"])
        self.assertEqual(config.stories, ["SHOP-3", "SHOP-4"])
        # One key is a list of one key, not a list of letters
        self.assertEqual(config.dependencies, {"SHOP-3": ["SHOP-2"], "SHOP-4": ["SHOP-2", "SHOP-3"]})

    def test_depends_on_must_be_keys(self):
        import io
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            js.load_gantt_config(write_toml(tmp, self.TEXT.replace('depends_on = "shop-2"', "depends_on = 5")))
