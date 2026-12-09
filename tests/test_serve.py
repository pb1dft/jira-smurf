"""Tests of the web server of `serve`, with a stand-in for the chart, so no Jira is needed."""
import http.client
import io
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from unittest import mock

from tests.helpers import js


class ServeTest(unittest.TestCase):
    allowed_hosts = ()

    def setUp(self):
        self.pages = ["<html>chart 1</html>"]
        self.history = tempfile.TemporaryDirectory()
        self.addCleanup(self.history.cleanup)
        patcher = mock.patch.object(js.defined_in("build_gantt_page"), "build_gantt_page", side_effect=self.build)
        patcher.start()
        self.addCleanup(patcher.stop)
        with redirect_stderr(io.StringIO()):
            self.server = js.make_chart_server("gantt.toml", self.history.name, None, 0,
                                               allowed_hosts=self.allowed_hosts)
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def build(self, config_path, history_dir, since, components):
        page = self.pages.pop(0)
        return (None, page) if page.startswith("Error") else (page, None)

    def request(self, method="GET", path="/", host=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"localhost:{self.port}")
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        return resp.status, body

    def test_the_chart_is_served_to_this_computer(self):
        self.assertEqual(self.request(), (200, "<html>chart 1</html>"))
        self.assertEqual(self.request(host=f"127.0.0.1:{self.port}")[0], 200)

    def test_other_names_and_origins_are_refused(self):
        """A web site that points its own name at this computer (DNS rebinding) cannot read the chart."""
        self.assertEqual(self.request(host="evil.example")[0], 421)
        self.assertEqual(self.request(host="localhost")[0], 421)
        self.assertEqual(self.request(headers={"Origin": "http://evil.example"})[0], 421)
        self.assertEqual(self.request(headers={"Origin": "null"})[0], 421)

    def test_the_chart_cannot_be_framed(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/", headers={"Host": f"localhost:{self.port}"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(resp.getheader("Content-Security-Policy"), "frame-ancestors 'none'")

    def test_unknown_paths(self):
        self.assertEqual(self.request(path="/plan.json")[0], 404)

    def test_refresh_needs_its_header(self):
        self.assertEqual(self.request("POST", "/refresh")[0], 404)

    def test_refresh_builds_and_stores_the_chart(self):
        self.pages.append("<html>chart 2</html>")
        with redirect_stderr(io.StringIO()):
            status, _ = self.request("POST", "/refresh", headers={"X-Jira-Smurf": "refresh"})
        self.assertEqual(status, 200)
        self.assertEqual(self.request(), (200, "<html>chart 2</html>"))
        self.assertTrue(any(name.startswith("gantt-") for name in os.listdir(self.history.name)))

    def test_failed_refresh_keeps_the_old_chart(self):
        self.pages.append("Error: Jira is down")
        status, body = self.request("POST", "/refresh", headers={"X-Jira-Smurf": "refresh"})
        self.assertEqual((status, body), (500, "Error: Jira is down"))
        self.assertEqual(self.request(), (200, "<html>chart 1</html>"))

    def test_refresh_that_cannot_store_the_chart_says_so(self):
        self.pages.append("<html>chart 2</html>")
        self.history.cleanup()  # the history folder is gone
        status, body = self.request("POST", "/refresh", headers={"X-Jira-Smurf": "refresh"})
        self.assertEqual(status, 500)
        self.assertIn("could not be stored", body)

    def test_refresh_from_another_site_is_refused(self):
        status, _ = self.request("POST", "/refresh", headers={"X-Jira-Smurf": "refresh",
                                                                "Origin": "http://evil.example"})
        self.assertEqual(status, 421)

    def test_the_served_chart_shows_the_refresh_button_and_the_stored_one_does_not(self):
        self.pages.append("<html><head></head>chart 2</html>")
        with redirect_stderr(io.StringIO()):
            self.request("POST", "/refresh", headers={"X-Jira-Smurf": "refresh"})
        self.assertIn('<meta name="jira-smurf-serve"', self.request()[1])
        stored = [name for name in os.listdir(self.history.name) if name.startswith("gantt-")]
        with open(os.path.join(self.history.name, stored[0]), encoding="utf-8") as f:
            self.assertNotIn("jira-smurf-serve", f.read())

    def test_a_path_prefix_of_a_reverse_proxy_works(self):
        """A reverse proxy may pass a prefix such as /gantt on instead of removing it."""
        self.assertEqual(self.request(path="/gantt/")[0], 200)
        self.assertEqual(self.request(path="/gantt/index.html")[0], 200)
        self.pages.append("<html>chart 2</html>")
        with redirect_stderr(io.StringIO()):
            status, _ = self.request("POST", "/gantt/refresh", headers={"X-Jira-Smurf": "refresh"})
        self.assertEqual(status, 200)

    def test_the_name_of_a_reverse_proxy_is_refused_unless_allowed(self):
        self.assertEqual(self.request(host="gantt.example.org")[0], 421)


class ReverseProxyTest(ServeTest):
    """The same tests, with the name of a reverse proxy allowed."""
    allowed_hosts = ("Gantt.Example.org",)

    def test_the_name_of_a_reverse_proxy_is_refused_unless_allowed(self):
        self.assertEqual(self.request(host="gantt.example.org")[0], 200)
        self.assertEqual(self.request(host="GANTT.example.org:8443")[0], 200)
        self.assertEqual(self.request(host="other.example.org")[0], 421)

    def test_refresh_through_the_reverse_proxy(self):
        """The proxy may put its own address in Host; the browser sends the name of the chart as Origin."""
        self.pages.append("<html>chart 2</html>")
        with redirect_stderr(io.StringIO()):
            status, _ = self.request("POST", "/gantt/refresh", headers={
                "X-Jira-Smurf": "refresh", "Origin": "https://gantt.example.org"})
        self.assertEqual(status, 200)
        status, _ = self.request("POST", "/refresh", host="gantt.example.org", headers={
            "X-Jira-Smurf": "refresh", "Origin": "https://evil.example"})
        self.assertEqual(status, 421)
        status, _ = self.request("POST", "/refresh", host="gantt.example.org", headers={
            "X-Jira-Smurf": "refresh", "Origin": "ftp://gantt.example.org"})
        self.assertEqual(status, 421)


class HostNamesTest(unittest.TestCase):
    def test_names_are_separated_by_commas_or_spaces(self):
        self.assertEqual(js.parse_host_names(" Gantt.example.org, other.example.org  third "),
                         ("gantt.example.org", "other.example.org", "third"))
        self.assertEqual(js.parse_host_names(""), ())


if __name__ == "__main__":
    unittest.main()
