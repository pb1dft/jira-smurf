"""Regression tests for the security review: escaping of Jira text, CSV formulas, JQL quoting and icon logins."""
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import requests

from tests.helpers import jira_state, js

import import_hours as ih

BREAKOUT = "x</script><script>alert(1)</script><!--   & done"


class ScriptJsonTest(unittest.TestCase):
    def test_text_cannot_end_the_script(self):
        text = js.js_json({"text": BREAKOUT})
        self.assertNotIn("<", text)
        self.assertNotIn(">", text)
        self.assertNotIn("&", text)
        self.assertNotIn(" ", text)
        self.assertEqual(json.loads(text), {"text": BREAKOUT})  # still the same value

    def test_chart_has_no_breakout(self):
        story = {"key": "SHOP-1", "title": BREAKOUT, "epic": "Epic <b>", "epic_key": "SHOP-9",
                 "assignee": "<img src=x onerror=alert(1)>", "auto_assigned": False, "status": "To Do",
                 "sprint": "", "due": "", "start_date": "", "created": "2026-11-01", "implementation_date": "",
                 "implementation_stretches": [], "implementation_status": "", "issue_type": "Story",
                 "issue_type_icon_url": "", "effort": 8, "total_hours": 8, "progress": 0, "time_spent": None,
                 "points": 1, "hours_estimate": None, "estimated": True,
                 "start": "2026-11-02", "end": "2026-11-03"}
        import io
        from contextlib import redirect_stdout, redirect_stderr
        page = io.StringIO()
        with redirect_stdout(page), redirect_stderr(io.StringIO()):
            js.write_gantt_html([story], {"to do": 0.0})
        lowered = page.getvalue().lower()
        # The page has its own script elements; none more may start inside the data
        self.assertEqual(lowered.count("</script"), lowered.count("<script"))
        self.assertNotIn("<img src=x", lowered)
        self.assertNotIn("x</script>", lowered)


def page_source():
    """Return the text of the page templates of the chart."""
    texts = []
    for name in sorted(os.listdir(js.TEMPLATE_DIR)):
        with open(os.path.join(js.TEMPLATE_DIR, name), encoding="utf-8") as f:
            texts.append(f.read())
    return "\n".join(texts)


class TemplateEscapingTest(unittest.TestCase):
    def test_jira_text_is_escaped_in_the_templates(self):
        source = page_source()
        for code in ('"<span>" + escapeText(task.text) + "</span>"',
                     '"<b>" + escapeText(task.text) + "</b><br/>"',
                     'return escapeText(task.text) + " " + Math.round(task.progress * 100)',
                     'var name = escapeText(task.assignee);',
                     'return escapeText(task.status || "");',
                     '"<span title=\'" + escapeText(task.sprint_name) + "\'>" + escapeText(task.sprint) + "</span>"',
                     '"\' title=\'" + escapeText(title) + "\'>impl "'):
            self.assertIn(code, source)


class ExportHeaderTest(unittest.TestCase):
    def test_html_export_names_its_encoding(self):
        """Without it, a web server that sends no charset makes browsers show "café" as "cafÃ©"."""
        out = io.StringIO()
        with redirect_stdout(out):
            js.write_html([], ["story_id"])
        self.assertTrue(out.getvalue().startswith('<!DOCTYPE html>\n<html><head><meta charset="utf-8">'))


class CsvTest(unittest.TestCase):
    def test_formulas_become_text(self):
        for value in ("=HYPERLINK(\"https://evil\",\"x\")", "+1", "-1+2", "@SUM(A1)", "\tx", "\rx"):
            self.assertEqual(js.csv_cell(value), "'" + value)

    def test_other_values_stay(self):
        for value in ("Sign-up form", "3", "", 5, -1, -2.5, "a=b"):
            self.assertEqual(js.csv_cell(value), value)


class JqlTest(unittest.TestCase):
    def test_backslash_and_quote(self):
        self.assertEqual(js.jql_string('a\\"b'), '"a\\\\\\"b"')
        self.assertEqual(js.component_clause(["x\\"]), ' AND component in ("x\\\\")')
        self.assertEqual(js.issue_type_clause(['Say "hi"']), 'issuetype in ("Say \\"hi\\"")')

    def test_qics_search_stays_in_the_budget_projects(self):
        with mock.patch.object(js.defined_in("search_issues"), "search_issues", return_value=[{"key": "SHOP-1"}]) as search:
            self.assertEqual(ih.find_qics_issue_keys({"SHOP", "OPS"}), ["SHOP-1"])
        self.assertEqual(search.call_args.args[0], 'worklogComment ~ "Qics" AND project in ("OPS", "SHOP")')


def icon_response(content_type="image/png", content=b"png", status=200, location=None):
    """Return a fake streamed response of requests.get for an icon."""
    response = mock.MagicMock(headers={"Content-Type": content_type, **({"Location": location} if location else {})},
                              status_code=status, is_redirect=location is not None)
    response.__enter__.return_value = response
    response.iter_content.side_effect = lambda size: (content[i:i + size] for i in range(0, len(content), size))
    return response


class IconLoginTest(unittest.TestCase):
    def download(self, url):
        """Return the keyword arguments of the download of url, or None when it is not downloaded."""
        with jira_state(cloud=True, api_url="https://example.atlassian.net"), redirect_stderr(io.StringIO()), \
                mock.patch.object(requests, "get", return_value=icon_response()) as get:
            js.fetch_icon_images([url])
        return get.call_args.kwargs if get.called else None

    def test_login_goes_to_jira(self):
        self.assertIn("auth", self.download(js.settings().url + "/images/icons/story.svg"))

    def test_no_login_for_other_sites(self):
        kwargs = self.download("https://elsewhere.example/icon.png")
        self.assertNotIn("auth", kwargs)
        self.assertNotIn("headers", kwargs)

    def test_no_login_for_another_atlassian_site(self):
        """An API token works on every site of the account, so it goes to the own site only."""
        self.assertNotIn("auth", self.download("https://attacker.atlassian.net/images/icons/story.svg"))

    def test_only_https_is_downloaded(self):
        self.assertIsNone(self.download("http://example.atlassian.net/icon.png"))
        self.assertIsNone(self.download("file:///etc/passwd"))

    def test_no_redirects_are_followed(self):
        self.assertFalse(self.download(js.settings().url + "/images/icons/story.svg")["allow_redirects"])


class IconTypeTest(unittest.TestCase):
    def icon(self, content_type="image/png", content=b"png", **more):
        with mock.patch.object(requests, "get", return_value=icon_response(content_type, content, **more)), \
                redirect_stderr(io.StringIO()):
            return js.fetch_icon_images(["https://elsewhere.example/icon.png"])

    def test_plain_image_types(self):
        self.assertEqual(self.icon("image/svg+xml; charset=utf-8"),
                         {"https://elsewhere.example/icon.png": "data:image/svg+xml;base64,cG5n"})

    def test_a_quote_in_the_type_is_refused(self):
        """The type goes into an attribute of the page, so a quote could add an onerror handler."""
        self.assertEqual(self.icon("image/png'onerror='alert(1)'x='"), {})
        self.assertEqual(self.icon("text/html"), {})

    def test_a_large_icon_is_refused(self):
        self.assertEqual(self.icon(content=b"x" * (js.ICON_MAX_BYTES + 1)), {})
        self.assertEqual(len(self.icon(content=b"x" * js.ICON_MAX_BYTES)), 1)

    def test_a_redirect_is_refused(self):
        self.assertEqual(self.icon(status=302, location="https://elsewhere.example/other.png"), {})

    def test_icon_is_escaped_in_the_template(self):
        self.assertIn("\"' src='\" + escapeText(image) + \"' alt=''>\"", page_source())


class DataCenterIconLoginTest(unittest.TestCase):
    def download(self, url):
        with mock.patch.object(js.settings(), "url", "https://jira.example.org"), \
                jira_state(cloud=False, api_url="https://jira.example.org"), redirect_stderr(io.StringIO()), \
                mock.patch.object(requests, "get", return_value=icon_response()) as get:
            js.fetch_icon_images([url])
        return get.call_args.kwargs if get.called else None

    def test_login_for_the_base_url_of_the_same_server(self):
        """Data Center gives icons on its base URL, which can have another path."""
        self.assertIn("headers", self.download("https://jira.example.org:443/jira/images/icons/story.svg"))

    def test_no_login_to_another_port_or_server(self):
        self.assertNotIn("headers", self.download("https://jira.example.org:8443/images/icons/story.svg"))
        self.assertNotIn("headers", self.download("https://jira.example.org.evil.example/x.svg"))

    def test_http_is_not_downloaded(self):
        self.assertIsNone(self.download("http://jira.example.org/images/icons/story.svg"))


class IssueKeyTest(unittest.TestCase):
    def test_keys_from_the_configuration_are_checked(self):
        js.check_issue_keys(["SHOP-1", "shop-22", "A_B2-3"], "[stories]", "gantt.toml")
        for key in ("../../2/user", "SHOP-1/worklog", "SHOP", "SHOP-1 OR project = X", 12):
            with self.subTest(key=key), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                js.check_issue_keys([key], "[stories]", "gantt.toml")

    def test_project_key_is_checked(self):
        with mock.patch.object(js.settings(), "project", "SHOP OR project = X"), \
                self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            js.validate_config()


class HoursFormatTest(unittest.TestCase):
    def test_rounds_half_up_as_the_page_does(self):
        self.assertEqual([js.format_hours(h) for h in (8, 7.5, 7.25, 7.95, 0.04)], ["8h", "7.5h", "7.3h", "8h", "0h"])


class SprintTextTest(unittest.TestCase):
    def test_sprint_text_without_closing_bracket_is_fast(self):
        """Malformed sprint text must not take quadratic time."""
        import time
        started = time.monotonic()
        with mock.patch.object(js.settings(), "sprint_field", "s"):
            self.assertEqual(js.sprints_of({"s": ["x" + "[" * 30000]}), [])
        self.assertLess(time.monotonic() - started, 1)


if __name__ == "__main__":
    unittest.main()
