"""Checks that a done story of an earlier plan stays in the chart when the configuration no longer finds it."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

from tests.helpers import js, write_toml

# run_gantt names the plan it saves after today, so the tests fix the day, as the demo does
TODAY = date(2026, 1, 7)
YESTERDAY = "2026-01-06"

CONFIG = """
start_date = "2026-01-05"

[team]
alice = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}

[statuses]
"To Do" = 0
"Done" = 100

[stories.X-1]
"""


def issue(key, status, issue_type="Story", components=()):
    """Return a Jira issue as the search returns it."""
    return {"key": key, "fields": {"summary": f"Title of {key}", "status": {"name": status},
                                   "issuetype": {"name": issue_type, "iconUrl": ""},
                                   "components": [{"name": name} for name in components],
                                   "created": "2026-01-05T09:00:00.000+0100"}}


def snapshot_story(key, status, progress):
    """Return a story as a plan snapshot stores it."""
    return {"key": key, "title": f"Title of {key}", "epic": "", "epic_key": "", "issue_type": "Bug",
            "issue_type_icon_url": "", "status": status, "progress": progress, "total_hours": 8,
            "remaining_hours": 8, "start": "2026-01-05", "end": "2026-01-06"}


class EarlierStoryKeysTest(unittest.TestCase):
    def test_keys_of_earlier_snapshots_not_in_the_plan(self):
        snapshots = [
            {"date": "2026-01-05", "stories": [snapshot_story("X-1", "To Do", 0), snapshot_story("X-2", "To Do", 0)]},
            {"date": "2026-01-06", "stories": [snapshot_story("X-2", "Done", 1), snapshot_story("X-3", "To Do", 0)]},
            {"date": "2026-01-07", "stories": [snapshot_story("X-4", "To Do", 0)]},
        ]
        self.assertEqual(js.earlier_story_keys(snapshots, {"X-1"}, date(2026, 1, 7)), ["X-2", "X-3"])


class RunGanttKeepsDoneStoriesTest(unittest.TestCase):
    def test_done_story_of_an_earlier_plan_stays_and_open_one_is_removed(self):
        yesterday = YESTERDAY
        jira = {"X-1": issue("X-1", "To Do"), "X-2": issue("X-2", "Done", "Bug"), "X-3": issue("X-3", "To Do")}
        searches = []

        def fetch_stories_by_keys(keys, warn_missing=True, start_date_field=None):
            searches.append(list(keys))
            return {key: jira[key] for key in keys if key in jira}

        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "plannings")
            os.makedirs(history)
            with open(os.path.join(history, f"plan-{yesterday}.json"), "w") as f:
                json.dump({"date": yesterday, "stories": [snapshot_story("X-1", "To Do", 0),
                                                          snapshot_story("X-2", "To Do", 0),
                                                          snapshot_story("X-3", "To Do", 0)]}, f)
            planned = run_with_history(tmp, history, CONFIG, fetch_stories_by_keys)

        self.assertEqual(planned, ["X-1", "X-2"])
        self.assertIn(["X-2", "X-3"], searches)

    def test_with_components_only_done_stories_of_those_components_stay(self):
        """A plan of other components may be in the same history, so their done stories stay out."""
        yesterday = YESTERDAY
        jira = {"X-1": issue("X-1", "To Do"), "X-2": issue("X-2", "Done", "Bug", ["Checkout"]),
                "X-3": issue("X-3", "Done", "Bug", ["Billing"]), "X-4": issue("X-4", "Done")}

        def fetch_stories_by_keys(keys, warn_missing=True, start_date_field=None):
            return {key: jira[key] for key in keys if key in jira}

        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "plannings")
            os.makedirs(history)
            with open(os.path.join(history, f"plan-{yesterday}.json"), "w") as f:
                json.dump({"date": yesterday, "stories": [snapshot_story(key, "To Do", 0)
                                                          for key in ("X-1", "X-2", "X-3", "X-4")]}, f)
            planned = run_with_history(tmp, history, 'components = ["Checkout"]\n' + CONFIG, fetch_stories_by_keys,
                                       check_components=lambda components, keys=(): components)

        self.assertEqual(planned, ["X-1", "X-2"])


def run_with_history(tmp, history, config, fetch_stories_by_keys, stderr=None, **more):
    """Run run_gantt with a fake Jira and return the keys of the stories in the plan it saved today."""
    fakes = dict(fetch_jira_fields=lambda: [], fetch_stories_by_keys=fetch_stories_by_keys,
                 fetch_all_status_changes=lambda issues: {i["key"]: [] for i in issues},
                 fetch_icon_images=lambda urls: {}, find_epic_icon_url=lambda *args, **kwargs: "",
                 library_files=lambda: None,
                 current_date=lambda: TODAY, current_time=lambda: datetime(TODAY.year, TODAY.month, TODAY.day, 9))
    fakes.update(more)
    with contextlib.ExitStack() as stack:
        # Each function is replaced in the module that defines it, as the other modules call it there
        for name, fake in fakes.items():
            stack.enter_context(mock.patch.object(js.defined_in(name), name, fake))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(stderr or io.StringIO()))
        js.run_gantt(write_toml(tmp, config), history)
    with open(os.path.join(history, f"plan-{TODAY.isoformat()}.json")) as f:
        return [s["key"] for s in json.load(f)["stories"]]


class SnapshotIconTest(unittest.TestCase):
    def test_an_icon_address_of_a_snapshot_is_not_downloaded(self):
        """Anyone who can write a snapshot file could make the chart fetch any address, so the icon of a
        story that left the plan comes from Jira."""
        jira = {"X-1": issue("X-1", "To Do"), "X-3": issue("X-3", "To Do", "Bug")}
        jira["X-3"]["fields"]["issuetype"]["iconUrl"] = "https://jira.example/bug.svg"
        hostile = dict(snapshot_story("X-3", "To Do", 0), issue_type_icon_url="https://evil.example/x.svg")
        downloaded = []
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "plannings")
            os.makedirs(history)
            with open(os.path.join(history, f"plan-{YESTERDAY}.json"), "w") as f:
                json.dump({"date": YESTERDAY, "stories": [snapshot_story("X-1", "To Do", 0), hostile]}, f)
            run_with_history(tmp, history, CONFIG, lambda keys, warn_missing=True, start_date_field=None:
                             {key: jira[key] for key in keys if key in jira},
                             fetch_icon_images=lambda urls: downloaded.extend(urls) or {})
        self.assertIn("https://jira.example/bug.svg", downloaded)
        self.assertNotIn("https://evil.example/x.svg", downloaded)


class RunGanttWorkloadTeamTest(unittest.TestCase):
    """The workload section has a row for the members of the Team member filter: those with stories in the chart."""
    TEAM_CONFIG = CONFIG.replace("alice = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}",
                                 "alice = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}\n"
                                 "bob = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}\n"
                                 "cat = {mon = 8, tue = 8, wed = 8, thu = 8, fri = 8}")

    def run_gantt(self, extra=""):
        jira = {"X-1": dict(issue("X-1", "To Do"))}
        jira["X-1"]["fields"]["assignee"] = {"displayName": "cat"}
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "plannings")
            os.makedirs(history)
            run_with_history(tmp, history, self.TEAM_CONFIG + extra,
                             lambda keys, warn_missing=True, start_date_field=None:
                                 {key: jira[key] for key in keys if key in jira},
                             write_gantt_html=lambda *args, **kwargs: calls.append(kwargs))
        return calls[0]

    def test_only_members_with_stories_get_a_workload_row(self):
        args = self.run_gantt()
        self.assertEqual(list(args["workload"]), ["cat"])
        self.assertEqual(list(args["workload_segments"]), ["cat"])
        # The colors of the rows still come from the place of each member in the whole team
        self.assertEqual(list(args["team"]), ["alice", "bob", "cat"])

    def test_no_workload_without_the_section(self):
        args = self.run_gantt("\n[visuals]\nshow_workload = false\n")
        self.assertIsNone(args["workload"])
        self.assertIsNone(args["workload_segments"])


class SearchKeysChunkTest(unittest.TestCase):
    def test_a_long_list_of_keys_is_searched_in_parts(self):
        keys = [f"X-{i}" for i in range(1, 251)]
        searches = []

        def search_issues(jql, fields, expand=None):
            found = jql[len("key in ("):jql.index(")")].split(", ")
            searches.append(found)
            return [{"key": key} for key in found]

        with mock.patch.object(js.defined_in("search_issues"), "search_issues", search_issues):
            issues = js.search_keys(keys, "summary", chunked=True)
        self.assertEqual([len(found) for found in searches], [100, 100, 50])
        self.assertEqual([issue["key"] for issue in issues], keys)

    def test_without_chunked_one_search_keeps_the_order(self):
        searches = []
        with mock.patch.object(js.defined_in("search_issues"), "search_issues",
                               lambda jql, fields, expand=None: searches.append(jql) or []):
            js.search_keys([f"X-{i}" for i in range(1, 251)], "summary", order_by="Rank ASC")
        self.assertEqual(len(searches), 1)
        self.assertTrue(searches[0].endswith("ORDER BY Rank ASC"))

    def test_stories_by_key_are_searched_in_parts(self):
        calls = []
        with mock.patch.object(js.defined_in("search_keys"), "search_keys",
                               lambda keys, fields, chunked=False: calls.append(chunked) or []):
            with contextlib.redirect_stderr(io.StringIO()):
                js.fetch_stories_by_keys(["X-1"], warn_missing=False)
        self.assertEqual(calls, [True])


if __name__ == "__main__":
    unittest.main()
