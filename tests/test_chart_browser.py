"""Browser tests of the demo chart: the controls work, and text from Jira cannot run as script.

They need Playwright and a Chromium or Chrome browser, and are skipped without them:

    uv run --with-requirements requirements.txt --with playwright python -m unittest tests.test_chart_browser

The chart loads the DHTMLX Gantt library from its CDN. That library is GPL-licensed, so it is not
part of this repository: the first run downloads its two files to ~/.cache/jira-smurf-test, and
later runs use that copy. Every other request of the page is blocked, so the tests are the same
offline, once the copy is there.
"""
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Playwright is not a dependency of the tool
    sync_playwright = None

from tests.helpers import js

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CDN = "https://cdn.dhtmlx.com/gantt/9.0/"
LIBRARY_FILES = ("dhtmlxgantt.js", "dhtmlxgantt.css")
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "jira-smurf-test", "dhtmlx-gantt-9.0")
HOSTILE = "</script><img src=x onerror=document.body.dataset.pwn=1>'\"><svg onload=document.body.dataset.pwn=2> "

# Runs the demo with HOSTILE text in every epic name, story title and assignee
HOSTILE_DEMO = """
import sys
sys.path.insert(0, {demo_dir!r})
import demo
H = {hostile!r}
for epic in demo.EPICS.values():
    epic["name"] += H
for key, story in demo.STORIES.items():
    demo.STORIES[key] = (story[0], story[1], story[2] + H, story[3], story[4] and story[4] + H) + story[5:]
demo.main(sys.argv[1])
"""


def library_files():
    """Return {file name: bytes} of the chart library, downloading it once, or None when that fails."""
    os.makedirs(CACHE, exist_ok=True)
    files = {}
    for name in LIBRARY_FILES:
        path = os.path.join(CACHE, name)
        if not os.path.exists(path):
            try:
                with urllib.request.urlopen(CDN + name, timeout=30) as resp, open(path + ".part", "wb") as f:
                    f.write(resp.read())
                os.replace(path + ".part", path)
            except OSError:
                return None
        with open(path, "rb") as f:
            files[name] = f.read()
    return files


def build_demo(out_dir, hostile=False):
    """Write the demo files to out_dir, with hostile text when asked, and return the chart's path."""
    demo = os.path.join(ROOT, "demo", "demo.py")
    args = [sys.executable, demo, out_dir] if not hostile else [
        sys.executable, "-c", HOSTILE_DEMO.format(demo_dir=os.path.dirname(demo), hostile=HOSTILE), out_dir]
    run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=300)
    if run.returncode:
        raise RuntimeError(run.stderr)
    return os.path.join(out_dir, "gantt.html")


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class ChartBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = library_files()
        if cls.library is None:
            raise unittest.SkipTest(f"the chart library is not in {CACHE} and could not be downloaded")
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch()
        except Exception:
            try:
                cls.browser = cls.playwright.chromium.launch(channel="chrome")
            except Exception as e:
                cls.playwright.stop()
                raise unittest.SkipTest(f"no Chromium or Chrome for Playwright ({e})")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.chart = build_demo(os.path.join(cls.tmp.name, "demo"))
        cls.hostile_chart = build_demo(os.path.join(cls.tmp.name, "hostile"), hostile=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.tmp.cleanup()

    def route(self, route):
        url = route.request.url
        if url.startswith("file:"):
            route.continue_()
        elif url.startswith(CDN) and url[len(CDN):] in self.library:
            name = url[len(CDN):]
            route.fulfill(body=self.library[name],
                          content_type="text/css" if name.endswith(".css") else "application/javascript")
        elif url.startswith("https://fonts."):
            route.fulfill(status=204, body="")  # the library's stylesheet asks for fonts; the page does not need them
        else:
            route.abort()

    def open(self, path, query=""):
        """Open a chart and return the page; page errors and console errors fail the test at its end."""
        # A fixed time zone, so the dates of the page do not depend on the machine around a clock change
        page = self.browser.new_page(viewport={"width": 1400, "height": 900}, timezone_id="Europe/Amsterdam")
        self.addCleanup(page.close)
        errors = []
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
        self.addCleanup(lambda: self.assertEqual(errors, []))
        page.route("**/*", self.route)
        page.goto("file://" + path + query)
        page.wait_for_function("window.gantt && gantt.getTaskCount() > 0")
        return page

    def settle(self, page):
        """Wait until the page has drawn: an opened section draws at its toggle event, a task later, and the
        workload hours follow once per frame."""
        page.evaluate("""new Promise(done => setTimeout(() =>
            requestAnimationFrame(() => requestAnimationFrame(done)), 0))""")

    def shown(self, page, story_key):
        return page.evaluate("""key => { let shown = null;
            gantt.eachTask(t => { if (t.story_key === key && !t.removed) shown = gantt.isTaskVisible(t.id); });
            return shown; }""", story_key)

    def search(self, page, text):
        page.locator("#search-input").fill(text)
        page.wait_for_function("t => document.getElementById('search-count').textContent.includes(t)",
                               arg="match")
        return page.locator("#search-count").inner_text()

    def test_epics_are_shown(self):
        page = self.open(self.chart)
        texts = page.evaluate("(() => { let r = []; gantt.eachTask(t => r.push(t.text)); return r; })()")
        for epic in ("Customer sign-up", "Shopping cart", "Invoice export", "Mobile layout"):
            self.assertTrue(any(epic in text for text in texts), epic)

    def test_done_stories_are_hidden_until_asked_for(self):
        page = self.open(self.chart)
        self.assertFalse(self.shown(page, "SHOP-11"))  # done
        page.locator("#show-done").check()
        self.assertTrue(self.shown(page, "SHOP-11"))

    def test_comparison(self):
        page = self.open(self.chart)
        self.assertEqual(page.locator("#compare-plan").input_value(), "2026-11-10")
        summary = page.locator("#changes-summary")
        self.assertIn("2026-11-10", summary.inner_text())
        page.locator("#compare-plan").select_option("none")
        self.assertFalse(summary.is_visible())
        self.assertIn("compare=none", page.url)

    def test_comparison_is_the_same_on_any_day(self):
        """What the plan said would be done by now counts from the moment of the chart, not of the viewer."""
        late = []
        for day in ("2026-11-13T10:00:00", "2027-06-01T10:00:00"):
            page = self.browser.new_page()
            self.addCleanup(page.close)
            page.clock.set_fixed_time(day)
            page.route("**/*", self.route)
            page.goto("file://" + self.chart)
            page.wait_for_function("window.gantt && gantt.getTaskCount() > 0")
            late.append(page.evaluate("(() => { let r = []; gantt.eachTask(t => t.late && r.push(t.story_key));"
                                      " return r.sort(); })()"))
        self.assertEqual(late[0], late[1])

    def test_search_finds_a_story_that_a_filter_hides(self):
        page = self.open(self.chart)
        self.assertEqual(self.search(page, "SHOP-11"), "1 match (1 hidden by filters)")
        self.assertTrue(self.shown(page, "SHOP-11"))

    def test_member_filter(self):
        page = self.open(self.chart)
        page.locator("#member-filter .member-badge", has_text="Alice Baker").click()
        assignees = page.evaluate("""(() => { let r = new Set();
            gantt.eachTask(t => { if (t.story_key && !t.is_epic && gantt.isTaskVisible(t.id)) r.add(t.assignee); });
            return [...r]; })()""")
        self.assertEqual(assignees, ["Alice Baker"])

    def test_half_year_and_year_zoom(self):
        page = self.open(self.chart)
        page.get_by_role("button", name="Half year", exact=True).click()
        self.assertEqual(page.evaluate("gantt.ext.zoom.getCurrentLevel()"), 4)
        tops = page.evaluate("[...document.querySelectorAll('.gantt_scale_line:first-child .gantt_scale_cell')]"
                             ".map(c => c.textContent)")
        self.assertTrue(tops and all(t[:3] in ("H1 ", "H2 ") for t in tops), tops)
        self.assertIn("active", page.get_by_role("button", name="Half year", exact=True).get_attribute("class"))
        page.get_by_role("button", name="Year", exact=True).click()
        bottoms = page.evaluate("[...document.querySelectorAll('.gantt_scale_line:last-child .gantt_scale_cell')]"
                                ".map(c => c.textContent.trim().slice(0, 2))")
        self.assertTrue(bottoms and set(bottoms) <= {"Q1", "Q2", "Q3", "Q4"}, bottoms)
        page.get_by_role("button", name="Half year", exact=True).click()
        # A half year starts on 1 January or 1 July, whatever the first date of the plan is
        tops_start = page.evaluate("""(() => { const s = gantt.getScale(); const months = [];
            for (let d = gantt.date.halfyear_start(new Date(s.trace_x[0])); d <= s.trace_x[s.trace_x.length - 1];
                 d = gantt.date.add(d, 1, "halfyear")) months.push(d.getMonth());
            return months; })()""")
        self.assertTrue(tops_start and set(tops_start) <= {0, 6}, tops_start)

    def test_chart_with_the_library_inside_loads_nothing_from_outside(self):
        files = {name: content.decode("utf-8") for name, content in self.library.items()}
        # The copy of the CDN is the version whose SHA-256 jira-smurf checks
        for name, content in self.library.items():
            self.assertTrue(js.is_checked(content, name), f"{name} is not dhtmlxGantt {js.LIBRARY_VERSION}")
        with open(self.chart, encoding="utf-8") as f:
            html = f.read()
        html = html.replace(f'<link rel="stylesheet" href="{CDN}dhtmlxgantt.css">',
                            f"<style>\n{js.inline_css(files['dhtmlxgantt.css'])}\n</style>")
        html = html.replace(f'<script src="{CDN}dhtmlxgantt.js"></script>',
                            f"<script>\n{js.inline_js(files['dhtmlxgantt.js'])}\n</script>")
        self.assertNotIn(CDN, html)
        path = os.path.join(self.tmp.name, "inline.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        page = self.browser.new_page(viewport={"width": 1400, "height": 900}, timezone_id="Europe/Amsterdam")
        self.addCleanup(page.close)
        outside, errors = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith("file:")
                   else (outside.append(route.request.url), route.abort()))
        page.goto("file://" + path)
        page.wait_for_function("window.gantt && gantt.getTaskCount() > 0")
        page.get_by_role("button", name="Year", exact=True).click()
        page.locator("#workload summary").click()
        self.assertEqual((outside, errors), ([], []))

    def test_year_fits_12_months_after_a_resize(self):
        page = self.open(self.chart)
        page.get_by_role("button", name="Year", exact=True).click()
        days = """(() => { const x = gantt.getScrollState().x;
            return (gantt.dateFromPos(x + gantt.$task.offsetWidth) - gantt.dateFromPos(x)) / 864e5; })()"""
        page.set_viewport_size({"width": 900, "height": 900})
        # The chart follows a resize after 150 ms; wait for it, however slow the machine is
        page.wait_for_function(f"Math.abs({days} - 365) <= 8", timeout=5000)
        self.assertAlmostEqual(page.evaluate(days), 365, delta=8)

    def test_critical_path(self):
        page = self.open(self.chart)
        # The chart only draws the bars on screen, so the classes come from its template for every bar
        classes = """(() => { let r = {critical: [], dim: 0};
            gantt.eachTask(t => { const c = gantt.templates.task_class(t.start_date, t.end_date, t).split(" ");
                if (c.includes("critical")) r.critical.push(t.story_key);
                if (c.includes("critical-dim")) r.dim++; });
            r.critical.sort(); return r; })()"""
        self.assertEqual(page.evaluate(classes), {"critical": [], "dim": 0})
        page.locator("#show-critical").check()
        marked = page.evaluate(classes)
        self.assertEqual(marked["critical"], ["SHOP-51", "SHOP-53"])
        self.assertGreater(marked["dim"], 0)
        self.assertGreater(page.locator(".gantt_task_line.critical-dim").count(), 0)
        tooltip = page.evaluate("""(() => { let text = "";
            gantt.eachTask(t => { if (t.story_key === "SHOP-53") text = gantt.templates.tooltip_text(t.start_date, t.end_date, t); });
            return text; })()""")
        self.assertIn("Critical path: blocked by SHOP-51", tooltip)
        page.locator("#show-critical").uncheck()
        self.assertEqual(page.evaluate(classes), {"critical": [], "dim": 0})

    def test_workload_section(self):
        page = self.open(self.chart)
        section = page.locator("#workload")
        self.assertIsNone(section.get_attribute("open"))  # closed at first
        # A closed section is not drawn, but its header has the dates of the hours
        self.assertEqual(page.locator("#workload-canvas > *").count(), 0)
        self.settle(page)
        self.assertRegex(page.locator("#workload-range").inner_text(), r"^\d\d \w{3} \d{4} – \d\d \w{3} \d{4}$")
        section.locator("summary").click()
        self.settle(page)
        self.assertEqual(page.locator(".workload-name:not([hidden])").count(), 4)
        self.assertGreater(page.locator("#workload-canvas .workload-work").count(), 0)
        page.locator("#member-filter .member-badge", has_text="Alice Baker").click()
        names = page.evaluate("""[...document.querySelectorAll(".workload-name:not([hidden])")]
            .map(n => n.getAttribute("data-member"))""")
        self.assertEqual(names, ["Alice Baker"])

    def test_available_hours_follow_the_dates_in_view(self):
        page = self.open(self.chart)
        page.locator("#workload summary").click()

        def hours():
            self.settle(page)
            return page.evaluate("""[...document.querySelectorAll(".workload-free-label")]
                .map(label => parseInt(label.textContent, 10))""")

        page.get_by_role("button", name="Year", exact=True).click()
        year, year_range = hours(), page.locator("#workload-range").inner_text()
        # Year shows and counts the next 12 months from the moment the chart was made, Half year the next 6.
        # The months end at the time of day they start, so the last whole day is the day before.
        expected = """months => { const end = gantt.date.add(new Date(nowMoment), months, "month");
            return rangeDay(nowMoment) + " \u2013 " + rangeDay(lastDayOf(gantt.date.day_start(end))); }"""
        self.assertEqual(year_range, page.evaluate(expected, 12))
        days_in_view = page.evaluate("""(() => { const x = gantt.getScrollState().x;
            return (gantt.dateFromPos(x + gantt.$task.offsetWidth) - gantt.dateFromPos(x)) / 864e5; })()""")
        self.assertAlmostEqual(days_in_view, 365, delta=4)
        self.assertLess(abs(page.evaluate("gantt.dateFromPos(gantt.getScrollState().x) - nowMoment")), 864e5)
        page.get_by_role("button", name="Half year", exact=True).click()
        half_year = hours()
        self.assertEqual(page.locator("#workload-range").inner_text(), page.evaluate(expected, 6))
        # The demo plan ends within 6 months, and the workload bars end with it, so the hours can be equal
        self.assertTrue(all(h <= y for h, y in zip(half_year, year)), (half_year, year))
        page.get_by_role("button", name="Year", exact=True).click()
        page.get_by_role("button", name="Day", exact=True).click()
        page.evaluate("scrollToToday()")
        day, day_range = hours(), page.locator("#workload-range").inner_text()
        self.assertNotEqual(day_range, year_range)
        self.assertRegex(day_range, r"^\d\d \w{3} \d{4} – \d\d \w{3} \d{4}$")
        self.assertTrue(all(d <= y for d, y in zip(day, year)) and sum(day) < sum(year), (day, year))
        # Scrolling to dates before the chart was made shows no available hours
        page.evaluate("gantt.scrollTo(0, null)")
        self.assertEqual(set(hours()), {0})

    def test_budget_of_max_hours_per_year(self):
        """With max_hours_per_year, the available hours are its part for the months in view, without
        the planned work. Holidays and days off do not lower the budget."""
        page = self.open(self.chart)
        page.locator("#workload summary").click()
        self.assertEqual(page.evaluate("monthsBetween(new Date(2027, 0, 8), new Date(2027, 6, 8))"), 6)
        self.assertEqual(page.evaluate("monthsBetween(new Date(2026, 11, 8, 21), new Date(2027, 11, 8, 21))"), 12)
        # The demo has no max_hours_per_year, so Alice Baker gets a budget here
        page.evaluate('BUDGET["Alice Baker"] = {hours: 1646}')

        def alice():
            self.settle(page)
            page.evaluate("updateWorkloadHours()")  # a changed BUDGET shows at the next scroll or zoom
            return page.evaluate("""parseInt([...document.querySelectorAll(".workload-name")]
                .find(n => n.getAttribute("data-member") === "Alice Baker")
                .querySelector(".workload-free-label").textContent, 10)""")

        def work(months):
            return page.evaluate("""months => pieceHours("Alice Baker", "work", nowMoment,
                gantt.date.add(new Date(nowMoment), months, "month"))""", months)

        for level, months, budget in (("Year", 12, 1646), ("Half year", 6, 823)):
            page.get_by_role("button", name=level, exact=True).click()
            self.assertEqual(alice(), round(budget - work(months)), level)
        # Planned work above the budget shows how far over it is
        page.evaluate('BUDGET["Alice Baker"] = {hours: 10}')
        self.assertEqual(alice(), round(5 - work(6)))
        self.assertLess(alice(), 0)
        # Only the months in the team have a budget: here the first 3 of the 6
        page.evaluate("""BUDGET["Alice Baker"] = {hours: 1646, in_team: [[null,
            gantt.date.date_to_str("%Y-%m-%d")(gantt.date.add(gantt.date.add(new Date(nowMoment), 3, "month"), -1, "day"))]]}""")
        self.assertAlmostEqual(alice(), 1646 / 4 - work(6), delta=6)
        # Dates before the chart was made have no budget: at the start of the timeline, only the part of the
        # view from that moment on counts
        page.evaluate('BUDGET["Alice Baker"] = {hours: 1646}')
        page.get_by_role("button", name="Day", exact=True).click()
        page.evaluate("gantt.scrollTo(0, null)")
        expected = page.evaluate("""(() => { const from = gantt.dateFromPos(0), to = gantt.dateFromPos(gantt.$task.offsetWidth);
            const months = to > nowMoment ? monthsBetween(new Date(Math.max(from, nowMoment)), to) : 0;
            return { past: (nowMoment - from) / 864e5, hours: Math.round(1646 * months / 12 - pieceHours("Alice Baker", "work", from, to)),
                     whole: Math.round(1646 * monthsBetween(from, to) / 12 - pieceHours("Alice Baker", "work", from, to)) }; })()""")
        self.assertGreater(expected["past"], 1)  # the view starts days before the chart was made
        self.assertEqual(alice(), expected["hours"])
        self.assertLess(expected["hours"], expected["whole"])

    def test_export_pdf_prints_the_whole_chart_and_puts_the_page_back(self):
        page = self.open(self.chart)
        height = page.evaluate("document.getElementById('gantt_here').style.height")
        page.get_by_role("button", name="Year", exact=True).click()
        self.settle(page)
        screen_range = page.locator("#workload-range").inner_text()
        page.evaluate("""window.print = () => { window.printed = {
            classes: document.documentElement.className,
            closed: document.querySelectorAll("details:not([open])").length,
            bars: document.querySelectorAll("#workload-canvas .workload-piece").length }; }""")
        page.locator("#pdf-button").click()
        printed = page.evaluate("window.printed")
        self.assertIn("printing", printed["classes"])
        # The sections below the chart are printed open, with the workload drawn
        self.assertEqual(printed["closed"], 0)
        self.assertGreater(printed["bars"], 0)
        # The whole timeline is printed, but the hours keep the dates of the screen
        page.evaluate("updateWorkloadHours()")
        self.assertEqual(page.locator("#workload-range").inner_text(), screen_range)
        self.assertIn("view)", page.title())  # the print dialog proposes the title as the file name
        page.evaluate("window.dispatchEvent(new Event('afterprint'))")
        self.assertNotIn("printing", page.evaluate("document.documentElement.className"))
        self.assertEqual(page.locator("#workload").get_attribute("open"), None)
        self.assertEqual(page.evaluate("document.getElementById('gantt_here').style.height"), height)
        self.assertNotIn("view)", page.title())

    def test_snapshot_date_cannot_run_as_script(self):
        """The date of a plan comes from a snapshot file, which anyone who can write it could change."""
        page = self.open(self.chart, "?compare=2026-11-10")
        self.assertTrue(page.evaluate("!!comparePlan"))
        page.evaluate("""h => { comparePlan.date = h; applyComparison(); }""", HOSTILE)
        page.wait_for_function("[...document.images].every(image => image.complete)")
        page.evaluate("new Promise(done => setTimeout(done, 50))")
        self.assertIsNone(page.evaluate("document.body.dataset.pwn"))
        self.assertIn(HOSTILE.strip(), page.locator("#changes-summary h3").inner_text())

    def test_jira_text_cannot_run_as_script(self):
        page = self.open(self.hostile_chart)
        page.locator("#show-done").check()
        # The critical path adds names to the tooltips, and the workload section has a row per name.
        # The critical stories of the demo go to team members of demo.toml, whose names are not
        # hostile, so their reasons get the hostile text here.
        page.locator("#show-critical").check()
        page.evaluate("h => gantt.eachTask(t => { if (t.critical) t.critical_reasons.push('after ' + h); })", HOSTILE)
        page.locator("#workload summary").click()
        # Render the grid, the bar text, the side text and the tooltip of every story and epic
        page.evaluate("""(() => {
            const box = document.createElement("div");
            document.body.appendChild(box);
            let html = "";
            gantt.eachTask(t => {
                html += gantt.templates.task_text(t.start_date, t.end_date, t);
                html += gantt.templates.tooltip_text(t.start_date, t.end_date, t);
                if (gantt.templates.rightside_text) html += gantt.templates.rightside_text(t.start_date, t.end_date, t);
                gantt.config.columns.forEach(c => { if (c.template) html += c.template(t); });
            });
            box.innerHTML = html;
        })()""")
        self.search(page, "Sign-up")
        # An injected onerror runs when its image fails: wait until every image is done, and a task more
        page.wait_for_function("[...document.images].every(image => image.complete)")
        page.evaluate("new Promise(done => setTimeout(done, 50))")
        self.assertEqual(page.evaluate("document.body.dataset.pwn"), None)
        self.assertEqual(page.evaluate("document.querySelectorAll('[onerror], [onload]').length"), 0)


if __name__ == "__main__":
    unittest.main()
