"""Checks the chart library: downloaded once, checked against its SHA-256, and put inside the page."""
import contextlib
import hashlib
import io
import os
import tempfile
import unittest
from unittest import mock

import requests

from tests.helpers import js

JS = b"window.lib = '</div>';"
CSS = (b"@font-face{font-family:Inter;src:url(https://fonts.gstatic.com/s/inter/a.ttf)}"
       b"@font-face{font-family:dhx-gantt-icons;src:url(data:font/woff;base64,AAAA)}.gantt{color:red}")
FILES = {"dhtmlxgantt.js": JS, "dhtmlxgantt.css": CSS}
HASHES = {name: hashlib.sha256(content).hexdigest() for name, content in FILES.items()}


def response(content, location=None):
    """Return a fake streamed response of requests.get."""
    resp = mock.MagicMock(headers={"Location": location} if location else {}, is_redirect=location is not None)
    resp.__enter__.return_value = resp
    resp.iter_content.side_effect = lambda size: (content[i:i + size] for i in range(0, len(content), size))
    return resp


class LibraryFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tmp.name}),
                      mock.patch.dict(js.defined_in("LIBRARY_FILES").LIBRARY_FILES, HASHES)):
            patch.start()
            self.addCleanup(patch.stop)
        self.served = dict(FILES)
        self.get = mock.patch.object(requests, "get", side_effect=lambda url, **kwargs: response(
            self.served[url.rsplit("/", 1)[1]])).start()
        self.addCleanup(mock.patch.stopall)

    def test_downloaded_once_and_then_read_from_the_cache(self):
        self.assertEqual(js.library_files(), {name: content.decode() for name, content in FILES.items()})
        self.assertEqual(self.get.call_count, 2)
        self.assertEqual(js.library_files()["dhtmlxgantt.js"], JS.decode())
        self.assertEqual(self.get.call_count, 2)  # no new download
        self.assertTrue(os.path.exists(os.path.join(js.cache_dir(), "dhtmlxgantt.js")))

    def test_downloads_go_to_the_cdn_over_https_without_redirects(self):
        js.library_files()
        url = self.get.call_args.args[0]
        self.assertTrue(url.startswith("https://cdn.dhtmlx.com/gantt/"), url)
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])

    def test_a_changed_file_is_refused_and_not_kept(self):
        self.served["dhtmlxgantt.js"] = b"window.evil = 1;"
        with self.assertRaises(js.LibraryError) as caught:
            js.library_files()
        self.assertIn("is not dhtmlxGantt", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(js.cache_dir(), "dhtmlxgantt.js")))

    def test_a_changed_file_in_the_cache_is_downloaded_again(self):
        js.library_files()
        with open(os.path.join(js.cache_dir(), "dhtmlxgantt.js"), "wb") as f:
            f.write(b"window.evil = 1;")
        self.assertEqual(js.library_files()["dhtmlxgantt.js"], JS.decode())
        self.assertEqual(self.get.call_count, 3)

    def test_a_redirect_is_refused(self):
        self.get.side_effect = lambda url, **kwargs: response(b"", location="https://elsewhere.example/x.js")
        with self.assertRaises(js.LibraryError):
            js.library_files()

    def test_a_failed_download_is_a_library_error(self):
        self.get.side_effect = requests.ConnectionError("offline")
        with self.assertRaises(js.LibraryError) as caught:
            js.library_files()
        self.assertIn("could not download", str(caught.exception))

    def test_a_too_large_file_is_refused(self):
        self.served["dhtmlxgantt.js"] = b"x" * (js.LIBRARY_MAX_BYTES + 1)
        with self.assertRaises(js.LibraryError):
            js.library_files()


class InlineTest(unittest.TestCase):
    def test_web_fonts_are_left_out_of_the_stylesheet(self):
        css = js.inline_css(CSS.decode())
        self.assertNotIn("fonts.gstatic.com", css)
        self.assertIn("dhx-gantt-icons", css)  # the icon font is inside the stylesheet
        self.assertIn(".gantt{color:red}", css)

    def test_the_text_cannot_end_its_element(self):
        self.assertEqual(js.inline_js("a = '</script><!--';"), "a = '<\\/script><\\!--';")
        self.assertNotIn("</style", js.inline_css(".a{content:'</style>'}"))


def page(library_files=None):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        js.write_gantt_html([], {}, library_files=library_files)
    return out.getvalue()


class PageLibraryTest(unittest.TestCase):
    def test_the_library_is_inside_the_page(self):
        html = page({name: content.decode() for name, content in FILES.items()})
        self.assertNotIn("cdn.dhtmlx.com", html)
        self.assertIn("<script>\nwindow.lib = '<\\/div>';\n</script>", html)
        self.assertIn(".gantt{color:red}", html)

    def test_without_the_files_the_page_loads_the_library_from_the_cdn(self):
        html = page()
        self.assertIn('<script src="https://cdn.dhtmlx.com/gantt/9.0/dhtmlxgantt.js"></script>', html)
        self.assertIn('<link rel="stylesheet" href="https://cdn.dhtmlx.com/gantt/9.0/dhtmlxgantt.css">', html)

    def test_a_refused_library_stops_the_run(self):
        """run_gantt stops with the reason, rather than write a chart with a library that is not checked."""
        def refuse():
            raise js.LibraryError("https://cdn.dhtmlx.com/gantt/9.0/dhtmlxgantt.js is not dhtmlxGantt 9.0.15")
        from tests.test_history import CONFIG, issue, run_with_history  # its fake Jira
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit):
            history = os.path.join(tmp, "plannings")
            os.makedirs(history)
            run_with_history(tmp, history, CONFIG, lambda keys, warn_missing=True, start_date_field=None:
                             {"X-1": issue("X-1", "To Do")}, stderr=err, library_files=refuse)
        self.assertIn("Error: https://cdn.dhtmlx.com/gantt/9.0/dhtmlxgantt.js is not dhtmlxGantt 9.0.15",
                      err.getvalue())


if __name__ == "__main__":
    unittest.main()
