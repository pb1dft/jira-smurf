"""Tests for the components setting: only stories with one of the given Jira components are planned."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import requests

from tests.helpers import jira_state, js, write_toml

BASE = """
start_date = "2026-11-02"
[team."Alice"]
mon = 8
[statuses]
"To Do" = 0
"Done" = 100
[epics.SHOP-1]
"""


class ComponentsConfigTest(unittest.TestCase):
    def load(self, extra):
        with tempfile.TemporaryDirectory() as tmp:
            return js.load_gantt_config(write_toml(tmp, extra + BASE))

    def test_default_is_no_filter(self):
        self.assertEqual(self.load("").components, ())

    def test_names_are_read(self):
        config = self.load('components = ["Checkout", " Warehouse "]\n')
        self.assertEqual(config.components, ("Checkout", "Warehouse"))

    def test_wrong_values_are_errors(self):
        for value in ('"Checkout"', '[1]', '[""]'):
            with self.subTest(value=value), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.load(f"components = {value}\n")
            self.assertIn("'components' must be a list", err.getvalue())


class ComponentsQueryTest(unittest.TestCase):
    def test_clause(self):
        self.assertEqual(js.component_clause(()), "")
        self.assertEqual(js.component_clause(["Checkout", 'Say "hi"']),
                         ' AND component in ("Checkout", "Say \\"hi\\"")')

    COMPONENTS = [{"name": "Checkout"}, {"name": "Payments"}, {"name": "Warehouse"}]

    def test_names_are_checked_and_spelled_as_in_jira(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.COMPONENTS):
            self.assertEqual(js.check_components(("checkout", "Warehouse")), ("Checkout", "Warehouse"))

    def test_unknown_component_is_an_error(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", return_value=self.COMPONENTS), \
                redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            js.check_components(("Checkut",))
        self.assertIn("SHOP has no component 'Checkut'. The components are: Checkout, Payments, Warehouse",
                      err.getvalue())

    def test_components_of_every_project_in_the_plan_count(self):
        lists = {"project/SHOP/components": self.COMPONENTS, "project/BETA/components": [{"name": "Mobile"}]}
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", side_effect=lambda path, params=None: lists[path]):
            self.assertEqual(js.check_components(("mobile", "Checkout"), ["BETA-1", "SHOP-2"]), ("Mobile", "Checkout"))

    def test_unreadable_list_keeps_the_names(self):
        with mock.patch.object(js.defined_in("jira_get"), "jira_get", side_effect=requests.ConnectionError("down")), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(js.check_components(("Checkut",)), ("Checkut",))

    def test_epic_stories_are_filtered(self):
        queries = []
        with jira_state(cloud=False, api_url="https://jira.example.org", epic_link_field="customfield_10005"), \
                mock.patch.object(js.defined_in("search_issues"), "search_issues", side_effect=lambda jql, fields: queries.append(jql) or []):
            js.fetch_stories_for_epic("SHOP-1", components=("Checkout",))
        self.assertEqual(queries, ['"Epic Link" = SHOP-1 AND issuetype in ("Story") AND component in '
                                   '("Checkout") ORDER BY key ASC'])

    def test_sprint_stories_are_filtered(self):
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", return_value=[]) as search:
            js.fetch_sprint_stories(True, False, components=("Warehouse",))
        self.assertIn('(sprint in openSprints()) AND component in ("Warehouse") ORDER BY',
                      search.call_args.args[0])


class ComponentsOptionsTest(unittest.TestCase):
    def chosen(self, *argv):
        return js.chosen_components(js.build_parser().parse_args(list(argv)))

    def test_configuration_is_kept_without_options(self):
        self.assertIsNone(self.chosen("gantt"))

    def test_component_can_be_repeated(self):
        self.assertEqual(self.chosen("gantt", "--component", "Checkout", "--component", "Payments"),
                         ["Checkout", "Payments"])
        self.assertEqual(self.chosen("serve", "--component", "Payments"), ["Payments"])

    def test_all_means_no_filter(self):
        self.assertEqual(self.chosen("gantt", "--all"), [])
        self.assertEqual(self.chosen("serve", "--all"), [])

    def test_blank_component_is_an_error(self):
        for value in ("", "  "):
            with self.subTest(value=value), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.chosen("gantt", "--component", value)
            self.assertIn("the component name is empty", err.getvalue())
        self.assertEqual(self.chosen("gantt", "--component", " Checkout "), ["Checkout"])

    def test_component_and_all_exclude_each_other(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.chosen("gantt", "--all", "--component", "Payments")

    def test_options_replace_the_configuration(self):
        seen = []

        def stop(*args, **kwargs):
            raise RuntimeError("stop")  # the Jira part is not needed for this test
        with tempfile.TemporaryDirectory() as tmp:
            path = write_toml(tmp, 'components = ["Checkout"]\n' + BASE)
            original = js.load_gantt_config

            def load(p):
                config = original(p)
                seen.append(config)
                return config
            for components, expected in ((None, ("Checkout",)), ([], ()),
                                         (["Payments", "Payments"], ("Payments",))):
                with mock.patch.object(js.defined_in("load_gantt_config"), "load_gantt_config", side_effect=load), \
                        mock.patch.object(js.defined_in("check_components"), "check_components", side_effect=lambda names, keys=(): names), \
                        mock.patch.object(js.defined_in("fetch_jira_fields"), "fetch_jira_fields", side_effect=stop), \
                        redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                    js.run_gantt(path, components=components)
                self.assertEqual(seen[-1].components, expected)


class EpicsFromJiraTest(unittest.TestCase):
    NO_EPICS = BASE.replace("[epics.SHOP-1]\n", "")

    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            return js.load_gantt_config(write_toml(tmp, text))

    def test_default_is_off_and_epics_are_needed(self):
        self.assertFalse(self.load(BASE).epics_from_jira)
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.load(self.NO_EPICS)
        self.assertIn("epics_from_jira is false", err.getvalue())

    def test_on_without_listed_epics(self):
        self.assertTrue(self.load("epics_from_jira = true\n" + self.NO_EPICS).epics_from_jira)

    def test_must_be_true_or_false(self):
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.load('epics_from_jira = "yes"\n' + BASE)
        self.assertIn("'epics_from_jira' must be true or false", err.getvalue())

    def test_jira_epics_come_after_listed_ones(self):
        seen = []
        original = js.load_gantt_config

        def load(path):
            seen.append(original(path))
            return seen[-1]

        def stop(*args, **kwargs):
            raise RuntimeError("stop")  # the rest of the run is not needed for this test
        with tempfile.TemporaryDirectory() as tmp:
            path = write_toml(tmp, 'epics_from_jira = true\nexclude = ["SHOP-3"]\n' + BASE)
            with mock.patch.object(js.defined_in("load_gantt_config"), "load_gantt_config", side_effect=load), \
                    mock.patch.object(js.defined_in("fetch_open_epics"), "fetch_open_epics",
                                      return_value=[("SHOP-2", "B"), ("SHOP-1", "A"), ("SHOP-3", "C")]), \
                    mock.patch.object(js.defined_in("fetch_jira_fields"), "fetch_jira_fields", side_effect=stop), \
                    redirect_stderr(io.StringIO()) as err, self.assertRaises(RuntimeError):
                js.run_gantt(path)
        self.assertEqual(seen[-1].epics, ["SHOP-1", "SHOP-2"])
        self.assertIn("Found 2 open epics in Jira, 1 of them not in [epics]", err.getvalue())


if __name__ == "__main__":
    unittest.main()


class EpicQueryTest(unittest.TestCase):
    def test_no_epic_link_query_when_the_epic_has_stories_in_other_components(self):
        queries = []

        def search(jql, fields, limit=None, expand=None):
            queries.append(jql)
            return [{"key": "SHOP-9"}] if jql == "parent = SHOP-1" else []
        with jira_state(cloud=True, api_url=js.settings().url, epic_link_field=js.CLOUD_EPIC_LINK_FIELD), \
                mock.patch.object(js.defined_in("search_issues"), "search_issues", side_effect=search):
            self.assertEqual(js.fetch_stories_for_epic("SHOP-1", components=("Checkout",)), [])
        self.assertFalse(any(q.startswith('"Epic Link"') for q in queries))
