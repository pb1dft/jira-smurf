"""Checks max_hours_per_year: a budget per member that the Workload per developer section shows.

The planner keeps the hours of the normal week; the budget only changes the available hours on the page.
"""
import contextlib
import io
import tempfile
import unittest
from datetime import date, datetime

from tests.helpers import js, write_toml

CONFIG = """
start_date = "{start}"
{extra}
[team.Ann]
mon = 8
tue = 8
wed = 8
thu = 8
fri = 8
{member}
[team.Bob]
mon = 8
tue = 8
wed = 8
thu = 8
fri = 8

[stories.X-1]
"""


def load(start="2027-01-01", extra="max_hours_per_year = 1646", member=""):
    """Return the configuration of CONFIG with the given settings."""
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
        return js.load_gantt_config(write_toml(tmp, CONFIG.format(start=start, extra=extra, member=member)))


class MaxHoursConfigTest(unittest.TestCase):
    def test_the_setting_is_read_for_every_member(self):
        config = load()
        self.assertEqual(config.max_hours_per_year, 1646)
        self.assertEqual({name: avail["max_hours_per_year"] for name, avail in config.team.items()},
                         {"Ann": 1646, "Bob": 1646})

    def test_no_limit_by_default_or_with_0(self):
        for extra in ("", "max_hours_per_year = 0"):
            config = load(extra=extra)
            self.assertEqual(config.max_hours_per_year, 0)
            self.assertNotIn("max_hours_per_year", config.team["Ann"])

    def test_a_member_limit_wins_over_the_global_one(self):
        for extra in ("max_hours_per_year = 1646", ""):
            config = load(extra=extra, member="max_hours_per_year = 1317")
            self.assertEqual(config.team["Ann"]["max_hours_per_year"], 1317)

    def test_wrong_values_stop_the_run(self):
        for extra, member in (("max_hours_per_year = -1", ""), ('max_hours_per_year = "1646"', ""),
                              ("max_hours_per_year = true", ""), ("", "max_hours_per_year = -5"),
                              ("max_hours_per_year = nan", ""), ("max_hours_per_year = inf", ""),
                              ("", "max_hours_per_year = nan"), ("", "max_hours_per_year = -inf")):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                load(extra=extra, member=member)

    def test_the_planner_keeps_the_hours_of_the_normal_week(self):
        avail = load().team["Ann"]
        self.assertEqual(js.hours_on(date(2027, 3, 1), avail), 8)
        _, end, _ = js.plan_work(datetime(2027, 3, 1), avail, 40)
        self.assertEqual(end, datetime(2027, 3, 6))  # a week of 8 hours a day


class WorkloadBudgetTest(unittest.TestCase):
    def test_budget_is_the_hours_of_a_year_of_each_member(self):
        """Holidays and days off come out of the time outside the budget, so they are not in it."""
        config = load(extra='max_hours_per_year = 1646\nholidays = ["2027-01-04"]',
                      member='days_off = ["2027-01-06"]\nmax_hours_per_year = 1317')
        self.assertEqual(js.workload_budget(config.team), {"Ann": {"hours": 1317}, "Bob": {"hours": 1646}})

    def test_budget_has_the_in_team_periods(self):
        """The page counts the budget only while the member is in the team."""
        config = load(member='in_team = ["2027-01-01 to 2027-03-31", "2027-09-01 to"]')
        self.assertEqual(js.workload_budget(config.team)["Ann"],
                         {"hours": 1646, "in_team": [["2027-01-01", "2027-03-31"], ["2027-09-01", None]]})

    def test_no_budget_without_the_setting(self):
        self.assertEqual(js.workload_budget(load(extra="").team), {})



class BudgetPageTest(unittest.TestCase):
    TEAM = {"Ann": {"mon": 8, "tue": 8, "wed": 8, "thu": 8, "fri": 8, "max_hours_per_year": 1646},
            "Bob": {"mon": 8, "tue": 8, "wed": 8, "thu": 8, "fri": 8, "max_hours_per_year": 1646},
            "Cat": {"mon": 8, "tue": 8, "wed": 8, "thu": 8, "fri": 8}}

    def render(self, workload):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            js.write_gantt_html([], {}, team=self.TEAM, workload=workload,
                                workload_segments={name: [] for name in workload})
        return out.getvalue()

    def test_only_members_with_a_row_get_a_budget(self):
        page = self.render({"Ann": {"2027-01-04": [8, 0, 0]}, "Cat": {"2027-01-04": [8, 0, 0]}})
        self.assertIn('"budget": {"Ann": {"hours": 1646}}', page)

    def test_a_member_with_a_budget_has_no_hours_until_the_script_fills_them_in(self):
        """The budget is of the dates in view, so the hours without it would be wrong until the script runs."""
        page = self.render({"Ann": {"2027-01-04": [8, 0, 0]}, "Cat": {"2027-01-04": [8, 0, 0]}})
        self.assertIn('<span>Ann</span><span class="workload-free-label"></span>', page)
        self.assertIn('<span>Cat</span><span class="workload-free-label">8 h available</span>', page)

if __name__ == "__main__":
    unittest.main()
