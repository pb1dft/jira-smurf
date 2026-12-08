"""Tests for Jira Data Center (on-premise): detection, login, search, sprints, epics and changelogs."""
import io
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime
from unittest import mock

import requests

from tests.helpers import jira_state, js

import import_hours as ih


class DataCenterCase(unittest.TestCase):
    """Runs each test against Data Center, with fresh caches."""
    cloud = False

    def setUp(self):
        self.addCleanup(js.use_client, js.client())
        js.reset_jira_state(cloud=self.cloud, api_url="https://jira.example.org")
        patcher = mock.patch.object(js.settings(), "epic_link_field", "")
        patcher.start()
        self.addCleanup(patcher.stop)


class DetectionTest(unittest.TestCase):
    def test_server_info_behind_a_login_means_data_center(self):
        cloud, _, err = self.detect("https://jira.example.org", status=401)
        self.assertFalse(cloud)
        self.assertEqual(err, "")

    def detect(self, url, setting="", server_info=None, error=None, status=200):
        response = mock.Mock(status_code=status)
        response.json.return_value = server_info or {}
        err = io.StringIO()
        try:
            with jira_state(), mock.patch.object(js.settings(), "url", url), \
                    mock.patch.object(js.settings(), "deployment", setting), \
                    mock.patch.object(requests, "get", return_value=response, side_effect=error) as get, \
                    redirect_stderr(err):
                return js.is_cloud(), get, err.getvalue()
        finally:
            self.last_error = err.getvalue()

    def test_setting_wins(self):
        self.assertFalse(self.detect("https://acme.atlassian.net", "datacenter")[0])
        self.assertTrue(self.detect("https://jira.example.org", "Cloud")[0])

    def test_atlassian_net_is_cloud_without_a_call(self):
        cloud, get, _ = self.detect("https://acme.atlassian.net")
        self.assertTrue(cloud)
        get.assert_not_called()

    def test_other_sites_are_asked(self):
        cloud, get, _ = self.detect("https://jira.example.org/jira", server_info={"deploymentType": "Server"})
        self.assertFalse(cloud)
        self.assertEqual(get.call_args.args[0], "https://jira.example.org/jira/rest/api/2/serverInfo")
        self.assertTrue(self.detect("https://jira.acme.com", server_info={"deploymentType": "Cloud"})[0])

    def test_unreachable_server_info_is_an_error(self):
        with self.assertRaises(SystemExit):
            self.detect("https://jira.example.org", error=requests.ConnectionError("down"))


class LoginTest(DataCenterCase):
    def test_personal_access_token(self):
        with mock.patch.object(js.settings(), "username", ""), mock.patch.object(js.settings(), "api_token", "pat"):
            self.assertEqual(js.jira_auth(), {"headers": {"Authorization": "Bearer pat"}})

    def test_username_and_password(self):
        with mock.patch.object(js.settings(), "username", "jdoe"), mock.patch.object(js.settings(), "api_token", "secret"):
            self.assertEqual(js.jira_auth(), {"auth": ("jdoe", "secret")})

    def test_requests_use_api_version_2(self):
        response = mock.Mock(content=b"{}")
        response.json.return_value = {}
        with mock.patch.object(requests, "request", return_value=response) as request:
            js.jira_get("field")
        self.assertEqual(request.call_args.args, ("GET", "https://jira.example.org/rest/api/2/field"))

    def test_email_is_not_required(self):
        with mock.patch.object(js.settings(), "email", ""):
            js.validate_config()  # does not exit


class SearchTest(DataCenterCase):
    def test_pages_with_start_at_in_a_post(self):
        bodies = []

        def post(path, body):
            bodies.append((path, dict(body)))
            issues = [{"key": f"SHOP-{n}"} for n in range(body["startAt"], min(body["startAt"] + 2, 3))]
            return {"issues": issues, "total": 3}
        with mock.patch.object(js.defined_in("jira_post"), "jira_post", side_effect=post), mock.patch.object(js.defined_in("PAGE_SIZE"), "PAGE_SIZE", 2):
            issues = js.search_issues("project = SHOP", "summary,status", expand="changelog")
        self.assertEqual([i["key"] for i in issues], ["SHOP-0", "SHOP-1", "SHOP-2"])
        self.assertEqual([b["startAt"] for _, b in bodies], [0, 2])
        self.assertEqual(bodies[0], ("search", {"jql": "project = SHOP", "fields": ["summary", "status"],
                                                "startAt": 0, "maxResults": 2, "expand": ["changelog"]}))

    def test_limit(self):
        with mock.patch.object(js.defined_in("jira_post"), "jira_post", return_value={"issues": [{"key": "A-1"}, {"key": "A-2"}],
                                                              "total": 50}) as post:
            self.assertEqual(js.search_issues("x", "*all", limit=1), [{"key": "A-1"}])
        self.assertEqual(post.call_args.args[1]["maxResults"], 1)

    def test_hours_import_finds_issues_the_same_way(self):
        with mock.patch.object(js.defined_in("jira_post"), "jira_post", return_value={"issues": [{"key": "SHOP-1"}], "total": 1}):
            self.assertEqual(ih.find_qics_issue_keys(), ["SHOP-1"])


SPRINT_TEXT = ("com.atlassian.greenhopper.service.sprint.Sprint@6f3a2b[id={id},rapidViewId=4,state={state},"
               "name={name},startDate={start},endDate=<null>,completeDate=<null>,sequence={id},goal=]")


class SprintTest(unittest.TestCase):
    def fields(self, *sprints):
        return {js.settings().sprint_field: list(sprints)}

    def test_data_center_text_is_read(self):
        fields = self.fields(
            SPRINT_TEXT.format(id=3, state="CLOSED", name="Sprint 3", start="2026-10-05T09:00:00.000+02:00"),
            SPRINT_TEXT.format(id=4, state="ACTIVE", name="Sprint 4, the big one", start="2026-10-19T09:00:00.000+02:00"),
            SPRINT_TEXT.format(id=5, state="FUTURE", name="Sprint 5", start="<null>"))
        sprints = js.sprints_of(fields)
        self.assertEqual([(s["id"], s["state"]) for s in sprints], [(3, "closed"), (4, "active"), (5, "future")])
        self.assertIsNone(sprints[2]["startDate"])
        self.assertEqual(js.get_sprint(fields), "Sprint 4, the big one")
        self.assertTrue(js.in_active_sprint(fields))

    def test_text_in_a_goal_does_not_change_other_items(self):
        text = SPRINT_TEXT.format(id=6, state="ACTIVE", name="Sprint 6", start="<null>").replace(
            "goal=]", "goal=Fix login, state=later, name=x]")
        sprint = js.sprints_of(self.fields(text))[0]
        self.assertEqual((sprint["state"], sprint["name"], sprint["goal"]), ("active", "Sprint 6", "Fix login, state=later, name=x"))

    def test_cloud_objects_still_work(self):
        fields = self.fields({"id": 1, "name": "S1", "state": "closed"}, {"id": 2, "name": "S2", "state": "future"})
        self.assertEqual(js.get_sprint(fields), "S2")
        self.assertFalse(js.in_active_sprint(fields))

    def test_unreadable_values_are_skipped(self):
        self.assertEqual(js.sprints_of(self.fields("garbage", None)), [])
        self.assertEqual(js.get_sprint({}), "")


class EpicTest(DataCenterCase):
    FIELDS = [{"id": "customfield_10100", "name": "Epic Link",
               "schema": {"custom": "com.pyxis.greenhopper.jira:gh-epic-link"}},
              {"id": "customfield_10101", "name": "Epic Name",
               "schema": {"custom": "com.pyxis.greenhopper.jira:gh-epic-label"}}]

    def test_epic_link_field_is_found(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.FIELDS) as get:
            self.assertEqual(js.epic_link_field(), "customfield_10100")
            self.assertEqual(js.epic_link_field(), "customfield_10100")
        get.assert_called_once()
        self.assertIn("customfield_10100", js.story_fields())

    def test_missing_field_is_reported(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.FIELDS[1:]), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(js.epic_link_field(), "")
        self.assertIn("JIRA_EPIC_LINK_FIELD", err.getvalue())

    def test_failed_lookup_is_tried_again_in_the_next_run(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", side_effect=requests.ConnectionError("down")) as get, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(js.epic_link_field(), "")
            # Not again in the same run, where every story asks for it
            self.assertEqual(js.epic_link_field(), "")
        self.assertEqual(get.call_count, 1)
        js.forget_failed_lookups()
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.FIELDS):
            self.assertEqual(js.epic_link_field(), "customfield_10100")

    def test_setting_wins(self):
        with mock.patch.object(js.settings(), "epic_link_field", "customfield_1"), mock.patch.object(js.defined_in("jira_get"), "jira_get") as get:
            self.assertEqual(js.epic_link_field(), "customfield_1")
        get.assert_not_called()

    def test_parent_is_not_the_epic(self):
        fields = {"parent": {"key": "SHOP-1"}, "customfield_10100": "SHOP-9"}
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.FIELDS):
            self.assertEqual(js.epic_key_of(fields), "SHOP-9")
            self.assertEqual(js.epic_key_of({"parent": {"key": "SHOP-1"}}), "")

    def test_epic_stories_use_only_the_epic_link(self):
        queries = []
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.FIELDS), \
                mock.patch.object(js.defined_in("search_issues"), "search_issues", side_effect=lambda jql, fields: queries.append(jql) or []):
            js.fetch_stories_for_epic("SHOP-9")
        self.assertEqual(queries, ['"Epic Link" = SHOP-9 AND issuetype in ("Story") ORDER BY key ASC'])


class CloudEpicTest(DataCenterCase):
    cloud = True

    def test_parent_first_then_epic_link(self):
        self.assertEqual(js.epic_key_of({"parent": {"key": "SHOP-1"}, "customfield_10014": "SHOP-9"}), "SHOP-1")
        self.assertEqual(js.epic_key_of({"customfield_10014": "SHOP-9"}), "SHOP-9")


def history(number, day, status):
    return {"id": str(number), "created": f"{day}T10:00:00.000+0100",
            "items": [{"field": "status", "toString": status}]}


class ChangelogTest(DataCenterCase):
    def test_changelogs_come_from_a_search(self):
        found = [{"key": "SHOP-1", "changelog": {"total": 1, "histories": [history(1, "2026-11-02", "Done")]}},
                 {"key": "SHOP-2", "changelog": {"total": 120, "histories": [history(2, "2026-11-03", "Done")]}}]
        full = {"changelog": {"histories": [history(3, "2026-10-01", "In Progress"), history(2, "2026-11-03", "Done")]}}
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", return_value=found) as search, \
                mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=full) as get:
            changes = js.fetch_all_status_changes([{"id": "1", "key": "SHOP-1"}, {"id": "2", "key": "SHOP-2"}])
        self.assertEqual(search.call_args.kwargs, {"expand": "changelog"})
        self.assertEqual(changes["SHOP-1"], [(date(2026, 11, 2), "Done")])
        # SHOP-2 has more histories than the search gives, so its whole changelog is fetched
        self.assertEqual(changes["SHOP-2"], [(date(2026, 10, 1), "In Progress"), (date(2026, 11, 3), "Done")])
        self.assertEqual(get.call_args.args[0], "issue/SHOP-2")

    def test_one_issue_falls_back_to_expand(self):
        full = {"changelog": {"histories": [history(1, "2026-11-02", "Done")]}}
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=full) as get:
            self.assertEqual(js.fetch_status_changes("SHOP-1"), [(date(2026, 11, 2), "Done")])
        self.assertEqual(get.call_args.kwargs["params"], {"fields": "status", "expand": "changelog"})


class VelocityTest(DataCenterCase):
    def test_finished_stories_without_status_category_date(self):
        found = [{"key": "A-1", "fields": {"resolutiondate": "2026-11-03T10:00:00.000+0100"}},
                 {"key": "A-2", "fields": {"resolutiondate": "2026-10-01T10:00:00.000+0200"}},
                 {"key": "A-3", "fields": {"statuscategorychangedate": "2026-11-10T10:00:00.000+0100"}},
                 {"key": "A-4", "fields": {}}, {"key": "A-5", "fields": {}}, {"key": "A-6", "fields": {}}]
        # Without a resolution date, the last status change is the day it was done
        history = {"A-4": [(date(2026, 11, 4), "In Progress"), (date(2026, 11, 12), "Done")],
                   "A-5": [(date(2026, 9, 1), "Done")]}
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", return_value=found) as search, \
                mock.patch.object(js.defined_in("fetch_all_status_changes"), "fetch_all_status_changes", return_value=history) as changes, \
                redirect_stderr(io.StringIO()) as err:
            issues = js.fetch_finished_stories(date(2026, 11, 2), date(2026, 11, 16))
        self.assertIn('status CHANGED DURING ("2026-11-02", "2026-11-16")', search.call_args.args[0])
        self.assertNotIn("statusCategoryChangedDate", search.call_args.args[0])
        self.assertEqual([i["key"] for i in changes.call_args.args[0]], ["A-4", "A-5", "A-6"])
        # A-6 has no history either, so when it was done is unknown: it is left out, not put in the first week
        self.assertEqual([i["key"] for i in issues], ["A-1", "A-3", "A-4"])
        self.assertIn("left out 1 finished issue without a resolution date or status history: A-6", err.getvalue())
        self.assertEqual(js.done_day(issues[2]["fields"]), date(2026, 11, 12))


def http_error(status):
    response = mock.Mock(status_code=status)
    return requests.HTTPError(f"{status}", response=response)


class SearchKeysTest(DataCenterCase):
    def test_unknown_keys_are_left_out(self):
        queries = []

        def search(jql, fields, expand=None):
            queries.append(jql)
            if "SHOP-404" in jql:
                raise http_error(400)
            return [{"key": "SHOP-1"}, {"key": "SHOP-2"}]

        def get(path, params=None):
            if path == "issue/SHOP-404":
                raise http_error(404)
            return {}
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", side_effect=search), \
                mock.patch.object(js.defined_in("jira_get"), "jira_get", side_effect=get), redirect_stderr(io.StringIO()) as err:
            found = js.fetch_stories_by_keys(["SHOP-2", "SHOP-404", "SHOP-1"])
        self.assertEqual(sorted(found), ["SHOP-1", "SHOP-2"])
        self.assertEqual(queries[-1], "key in (SHOP-2, SHOP-1) ORDER BY key ASC")
        self.assertIn("story SHOP-404 not found", err.getvalue())

    def test_other_errors_are_raised(self):
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", side_effect=http_error(500)), \
                self.assertRaises(requests.HTTPError):
            js.search_keys(["SHOP-1"], "summary")


class WorklogTest(DataCenterCase):
    ROW = ih.QicsRow(id="7", employee="Jan", started=datetime(2026, 11, 3, 9, tzinfo=ih.TIMEZONE),
                     hours=1.5, budget="B1", description="Work", task="")

    def test_comment_is_plain_text(self):
        body = ih._worklog_body(self.ROW)
        self.assertEqual(body["comment"], "Jan: Work — Qics #7")
        self.assertEqual(body["timeSpentSeconds"], 5400)

    def test_plain_text_comments_are_read(self):
        page = {"total": 1, "worklogs": [{"id": "10", "started": "2026-11-03T09:00:00.000+0100",
                                          "timeSpentSeconds": 3600, "comment": "Jan: Work — Qics #7"}]}
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=page):
            found, _ = ih.fetch_qics_worklogs(["SHOP-1"])
        self.assertEqual(found["7"].comment, "Jan: Work — Qics #7")

    def test_writes_go_through_the_shared_request(self):
        with mock.patch.object(js.defined_in("jira_request"), "jira_request") as request:
            ih._jira_write("POST", "issue/SHOP-1/worklog", {"a": 1}, {"adjustEstimate": "leave"})
        request.assert_called_once_with("POST", "issue/SHOP-1/worklog", params={"adjustEstimate": "leave"},
                                        body={"a": 1}, timeout=60)


if __name__ == "__main__":
    unittest.main()
