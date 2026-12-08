"""The output: the Gantt chart page from its templates, the budget and trend charts, and the CSV and HTML exports."""

import html
import json
import math
import os
import re
import sys
from datetime import date, timedelta

from . import clock, jira_api, gantt_config, issue_data, scheduling, plan_store, library


def js_json(value, **kwargs):
    """Return value as JSON that is safe inside an HTML <script> element.

    json.dumps leaves "</script>" and "<!--" as they are, so text from Jira such as a story title
    could end the script and run its own. Escaping <, >, & and the JavaScript line separators keeps
    the JSON the same value.
    """
    return (json.dumps(value, **kwargs).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def format_hours(hours):
    """Return hours as "8h" or "7.5h"."""
    # Half up to one decimal, as the page does when a filter adds up the hours again
    tenths = math.floor(hours * 10 + 0.5) / 10
    return f"{tenths:.0f}h" if tenths == int(tenths) else f"{tenths:.1f}h"


def format_points(points):
    """Return story points as "5" or "0.5", or "" for a story without points."""
    return "" if points is None else f"{points:g}"


def sprint_number(sprint):
    """Return the number at the end of a sprint name, such as "26" for "DTIC Sprint 26", or the whole name."""
    match = re.search(r"(\d+)\s*$", sprint)
    return match.group(1) if match else sprint


def format_signed(value, unit):
    """Return a number with its sign and unit, for example "+8h" or "−3 working days"."""
    sign = "+" if value > 0 else "−" if value < 0 else ""
    number = format_hours(abs(value))[:-1] if unit == "h" else f"{abs(value):g}"
    return f"{sign}{number}{unit}"


def budget_html(series, active_statuses):
    """Return the HTML of the budget section: a small line chart per epic with Baseline, Spent and EAC.

    series is the list of budget_series results and active_statuses the lowercase statuses whose cards
    are shown while "Show done stories" is off (data-active="1"). Returns "" when no series has weeks.
    Each week has an invisible full-height rectangle with a title, which shows the three values on hover.
    """
    width, height = 300, 170
    left, right, top, bottom = 38, 8, 8, 24

    def hours(value):
        return "\u2013" if value is None else f"{value:.0f} h"

    cards = []
    for item in series:
        weeks = item["weeks"]
        if not weeks:
            continue
        baseline = item["baseline"]
        top_value = max([baseline or 0] + list(item["spent"]) + [v for v in item["eac"] if v is not None])
        y_max = 4 * plan_store.nice_ceiling(top_value * 1.1 / 4)
        plot_width, plot_height = width - left - right, height - top - bottom
        step = plot_width / len(weeks)

        def x_of(index):
            return left + step * (index + 0.5)

        def y_of(value):
            return top + plot_height * (1 - value / y_max)

        parts = [f'<svg class="budget-svg" viewBox="0 0 {width} {height}" role="img" '
                 f'aria-label="Budget of {html.escape(item["name"])}">']
        for tick in range(5):
            value = y_max * tick // 4
            parts.append(f'<line class="grid" x1="{left}" y1="{y_of(value):.1f}" x2="{width - right}" '
                         f'y2="{y_of(value):.1f}"/>')
            parts.append(f'<text class="axis" x="{left - 4}" y="{y_of(value) + 3:.1f}" '
                         f'text-anchor="end">{value:.0f}</text>')
        label_every = -(-len(weeks) // 8)
        for index, week in enumerate(weeks):
            if index % label_every == 0:
                parts.append(f'<text class="axis" x="{x_of(index):.1f}" y="{height - 8}" '
                             f'text-anchor="middle">W{week.isocalendar()[1]:02d}</text>')
        if baseline is not None:
            parts.append(f'<line class="budget-baseline" x1="{left}" y1="{y_of(baseline):.1f}" '
                         f'x2="{width - right}" y2="{y_of(baseline):.1f}"/>')
        parts.append(f'<line class="budget-now" x1="{x_of(len(weeks) - 1):.1f}" y1="{top}" '
                     f'x2="{x_of(len(weeks) - 1):.1f}" y2="{top + plot_height}"/>')
        spent_points = [(x_of(i), y_of(v)) for i, v in enumerate(item["spent"])]
        eac_points = [(x_of(i), y_of(v)) for i, v in enumerate(item["eac"]) if v is not None]
        for name, points in (("spent", spent_points), ("eac", eac_points)):
            joined = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
            parts.append(f'<polyline class="budget-{name}" points="{joined}"/>')
        # Spent has round dots and EAC square ones, so the lines differ by more than color
        parts.extend(f'<circle class="budget-spent-dot" cx="{x:.1f}" cy="{y:.1f}" r="3"/>' for x, y in spent_points)
        parts.extend(f'<rect class="budget-eac-dot" x="{x - 3:.1f}" y="{y - 3:.1f}" width="6" height="6"/>'
                     for x, y in eac_points)
        for index, week in enumerate(weeks):
            iso_year, iso_week, _ = week.isocalendar()
            parts.append(f'<rect class="budget-hover" x="{x_of(index) - step / 2:.1f}" y="{top}" '
                         f'width="{step:.1f}" height="{plot_height}"><title>W{iso_week:02d}-{iso_year}: '
                         f'Baseline {hours(baseline)}, Spent {hours(item["spent"][index])}, '
                         f'EAC {hours(item["eac"][index])}</title></rect>')
        parts.append("</svg>")

        active = "1" if item["status"].lower() in active_statuses else "0"
        summary = (f'Baseline {hours(baseline)} \u00b7 Spent {hours(item["spent"][-1])} \u00b7 '
                   f'EAC {hours(item["eac"][-1])}')
        cards.append(f'<div class="budget-card" data-active="{active}">'
                     f'<div class="budget-title">{html.escape(item["name"])} '
                     f'<span class="budget-key">{html.escape(item["key"])}</span></div>'
                     f'<div class="budget-summary">{summary}</div>{"".join(parts)}</div>')
    if not cards:
        return ""
    legend = ('<span class="budget-legend">'
              '<span class="budget-legend-item"><span class="swatch baseline"></span>Baseline</span>'
              '<span class="budget-legend-item"><span class="swatch spent circle"></span>Spent</span>'
              '<span class="budget-legend-item"><span class="swatch eac square"></span>EAC</span></span>')
    # A section that opens and closes, as the workload section; open at first
    return (f'<details id="budget" open><summary><h3>Budget per epic</h3>{legend}</summary>'
            f'<div class="budget-grid">{"".join(cards)}</div></details>')


def below_chart_html(trend, budget, visuals):
    """Return the trend chart and the budget section, each when its visuals setting is on."""
    return (trend if visuals["show_trend"] else "") + (budget if visuals["show_budget"] else "")


def trend_html(snapshots, epic_color_map, holidays, compare_date=None, epic_spaces=None,
               workdays=scheduling.DEFAULT_WORKDAYS):
    """Return the HTML of a milestone trend chart: the planned end of each epic at each run.

    The table below the chart compares the latest run with the run of compare_date, or with
    the oldest run if compare_date is None. With epic_spaces, {epic name: Jira space name}, the
    table has a header row above the epics of each space.

    The x axis is the run date and the y axis the planned end date. A flat line means the
    end date did not move. Only epics in epic_color_map are drawn, in their epic color.
    """
    if len(snapshots) < 2:
        return ""
    width, height = 900, 420
    left, right, top, bottom = 90, 20, 20, 50
    plot_w, plot_h = width - left - right, height - top - bottom

    # {epic: [(run date, last planned day), ...]} and the same for the whole plan
    series = {epic: [] for epic in epic_color_map}
    whole_plan = []
    for snap in snapshots:
        run = date.fromisoformat(snap["date"])
        for epic, (_, end) in scheduling.epic_spans(snap["stories"]).items():
            if epic in series:
                series[epic].append((run, scheduling.last_day(end)))
        if snap["stories"]:
            whole_plan.append((run, max(scheduling.last_day(s["end"]) for s in snap["stories"])))
    series = {epic: points for epic, points in series.items() if points}

    runs = [date.fromisoformat(s["date"]) for s in snapshots]
    all_ends = [d for points in series.values() for _, d in points] + [d for _, d in whole_plan]
    x_min, x_max = runs[0], runs[-1]
    y_min, y_max = min(all_ends + [x_min]), max(all_ends + [x_max])
    x_span = max((x_max - x_min).days, 1)
    y_span = max((y_max - y_min).days, 1)

    def x(d):
        return left + (d - x_min).days / x_span * plot_w

    def y(d):
        return top + plot_h - (d - y_min).days / y_span * plot_h

    parts = [f'<svg id="trend-svg" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="Planned end date of each epic at each run">']

    # Horizontal grid lines and y labels at the first day of each month
    d = date(y_min.year, y_min.month, 1)
    while d <= y_max:
        if d >= y_min:
            parts.append(f'<line class="grid" x1="{left}" x2="{left + plot_w}" y1="{y(d):.1f}" y2="{y(d):.1f}"/>')
            parts.append(f'<text class="axis" x="{left - 8}" y="{y(d) + 4:.1f}" text-anchor="end">'
                         f'{d.strftime("%Y-%m")}</text>')
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)

    # X labels at the first day of each month
    d = date(x_min.year, x_min.month, 1)
    while d <= x_max:
        if d >= x_min:
            parts.append(f'<line class="grid" x1="{x(d):.1f}" x2="{x(d):.1f}" y1="{top}" y2="{top + plot_h}"/>')
            parts.append(f'<text class="axis" x="{x(d):.1f}" y="{top + plot_h + 18}" text-anchor="middle">'
                         f'{d.strftime("%Y-%m")}</text>')
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    parts.append(f'<text class="axis" x="{left + plot_w / 2:.0f}" y="{height - 6}" text-anchor="middle">Run date</text>')

    # Diagonal where the planned end equals the run date: an epic that reaches it is done
    lo, hi = max(x_min, y_min), min(x_max, y_max)
    if lo < hi:
        parts.append(f'<line class="diagonal" x1="{x(lo):.1f}" y1="{y(lo):.1f}" x2="{x(hi):.1f}" y2="{y(hi):.1f}"/>')

    def draw(name, points, color, css_class):
        coords = " ".join(f"{x(r):.1f},{y(e):.1f}" for r, e in points)
        label = html.escape(name)
        parts.append(f'<g class="trend-series {css_class}" data-epic="{label}">')
        parts.append(f'<polyline points="{coords}" stroke="{color}"><title>{label}</title></polyline>')
        for r, e in points:
            parts.append(f'<circle cx="{x(r):.1f}" cy="{y(e):.1f}" r="4" fill="{color}">'
                         f'<title>{label}\nRun {r}: planned end {e}</title></circle>')
        parts.append('</g>')

    for epic, points in series.items():
        draw(epic, points, epic_color_map[epic], "")
    draw("Whole plan", whole_plan, "#333", "whole-plan")
    parts.append('</svg>')

    legend = "".join(
        f'<span class="trend-legend-item" data-epic="{html.escape(epic)}">'
        f'<span class="swatch" style="background:{color}"></span>{html.escape(epic)}</span>'
        for epic, color in list(epic_color_map.items()) + [("Whole plan", "#333")]
        if epic in series or epic == "Whole plan"
    )

    compare_run = date.fromisoformat(compare_date) if compare_date else runs[0]

    def table_row(name, points, css_class=""):
        then, last = dict(points).get(compare_run), points[-1][1]
        if then is None:
            then_cell = moved_cell = "–"
        else:
            moved = scheduling.working_days_between(then + timedelta(days=1), last + timedelta(days=1), holidays, workdays)
            then_cell = then.isoformat()
            moved_cell = format_signed(moved, " working days") if moved else "no change"
        row_class = f' class="{css_class}"' if css_class else ""
        return (f"<tr{row_class}><td>{html.escape(name)}</td><td>{then_cell}</td>"
                f"<td>{last}</td><td>{moved_cell}</td></tr>")

    rows = []
    current_space = None
    for name, points in series.items():
        space = (epic_spaces or {}).get(name, "")
        # An epic without a space after a space group gets its own header, so it does not look part of that group
        if epic_spaces and space != current_space and (space or current_space):
            rows.append(f'<tr class="space-row"><th colspan="4">{html.escape(space or "No space")}</th></tr>')
        current_space = space
        rows.append(table_row(name, points))
    rows.append(table_row("Whole plan", whole_plan, "whole-plan-row"))
    table = ("<table><tr><th>Epic</th>"
             f"<th>Planned end {compare_run}</th>"
             "<th>Latest planned end</th><th>Moved</th></tr>" + "".join(rows) + "</table>")

    # The section opens and closes as one, with the chart and the table in it. It is closed at first.
    return f"""<details id="trend"><summary><h3>Planned end date per run</h3></summary>
<div class="trend-body">
<p class="trend-help">Each line is an epic. A flat line means its planned end did not move.
A rising line means it moved later. The gray diagonal shows where the planned end equals the run date.</p>
<div id="trend-legend">{legend}</div>
{"".join(parts)}
{table}
</div></details>"""


# Icons shown before the title in the Story column, by lowercase Jira issue type
ISSUE_TYPE_ICONS = {
    "epic": "📖",
    "story": "🔖",
    "bug": "🐛",
    "task": "🔧",
    "sub-task": "🔩",
    "subtask": "🔩",
    "spike": "🔬",
    "improvement": "📈",
    "new feature": "✨",
    "feature": "✨",
    "initiative": "🎯",
    "test": "🧪",
    "incident": "🚨",
    "support request": "🛟",
    "technical debt": "🧹",
}


OTHER_ISSUE_TYPE_ICON = "📄"


def issue_type_icon(issue_type):
    """Return the icon for a Jira issue type name, or "" if the name is empty."""
    if not issue_type:
        return ""
    return ISSUE_TYPE_ICONS.get(issue_type.lower(), OTHER_ISSUE_TYPE_ICON)


# The thin line of a space row in the timeline
SPACE_COLOR = "#8a9bb0"


EPIC_COLORS = [
    "#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f",
    "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac",
]


MEMBER_COLORS = ["#e15759", "#4e79a7", "#59a14f", "#b07aa1", "#f28e2b", "#76b7b2", "#9c755f", "#edc948",
                 "#ff9da7", "#bab0ac"]


def member_initials(name):
    """Return the initials of a team member: "Rolf Heller" is "RH", "jeroen.de.koning" is "JK"."""
    words = [w for w in re.split(r"[\s._-]+", name) if w]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[-1][0]).upper()


def days_off_marks(team, holidays, bar_from=gantt_config.DEFAULT_VISUALS["days_off_bar_from"]):
    """Return the days off of each team member, for the marks in the date header of the chart.

    The result is [{name, initials, color, runs: [{first, last, days, lane}]}], one entry per member
    with days off, in the order of [team]. A run is a period of days off: its days are the working
    days of the member in it, so without weekends, holidays, days with 0 hours and days outside the
    team. Two days off are in one run when the member has no working day between them. A run of
    bar_from days or more is shown as one bar, in its lane; a shorter run has lane None.
    """
    holidays = set(holidays)

    def works(d, avail):
        return d not in holidays and scheduling.is_in_team(d, avail) and avail.get(scheduling.DAY_KEYS[d.weekday()], 0) > 0

    members = []
    for i, (name, avail) in enumerate(team.items()):
        days = sorted(d for d in avail.get("own_days_off", ()) if works(d, avail))
        runs = []
        for d in days:
            if runs:
                last = runs[-1]["days"][-1]
                between = (last + timedelta(days=n) for n in range(1, (d - last).days))
                if not any(works(b, avail) for b in between):
                    runs[-1]["days"].append(d)
                    continue
            runs.append({"days": [d]})
        if runs:
            members.append({"name": name, "initials": member_initials(name),
                            "color": MEMBER_COLORS[i % len(MEMBER_COLORS)], "runs": runs})
    # The bars of long runs that overlap go in lanes above each other
    lane_ends = []
    long_runs = sorted((r for m in members for r in m["runs"] if len(r["days"]) >= bar_from),
                       key=lambda r: r["days"][0])
    for run in long_runs:
        lane = next((n for n, end in enumerate(lane_ends) if end < run["days"][0]), len(lane_ends))
        if lane == len(lane_ends):
            lane_ends.append(None)
        lane_ends[lane] = run["days"][-1]
        run["lane"] = lane
    for m in members:
        m["runs"] = [{"first": r["days"][0].isoformat(), "last": r["days"][-1].isoformat(),
                      "days": [d.isoformat() for d in r["days"]], "lane": r.get("lane")} for r in m["runs"]]
    return members


def workload_html(workload, team):
    """Return the HTML of the "Workload per developer" section, or "" without workload.

    workload is the workload_days result. The section is closed at first. Each member has a row with a
    color mark, the name and the free hours from now to the end of the plan; the script of the chart
    draws the bars of the rows on its timeline, and changes the free hours to those of the dates in view,
    which the header of the section shows.
    """
    if not workload:
        return ""
    names = list(team)
    rows = []
    for n, (name, days) in enumerate(workload.items()):
        index = names.index(name) if name in names else n
        color = MEMBER_COLORS[index % len(MEMBER_COLORS)]
        free = sum(max(0, normal - work - off) for normal, work, off in days.values())
        # The budget of a member with max_hours_per_year is of the dates in view, which only the script knows
        free_label = "" if team.get(name, {}).get("max_hours_per_year") else f"{free:.0f} h available"
        rows.append(f'<div class="workload-name" data-member="{html.escape(name)}">'
                    f'<span class="workload-dot" style="background:{color}"></span>'
                    f'<span>{html.escape(name)}</span><span class="workload-free-label">{free_label}</span></div>')
    legend = ''.join(f'<span class="workload-swatch workload-{kind}"></span>{label}'
                     for kind, label in (("work", "work"), ("off", "time off"), ("free", "available")))
    return (f'<details id="workload"><summary><h3>Workload per developer</h3>'
            f'<span class="workload-legend">{legend}</span><span id="workload-range"></span></summary>'
            f'<div id="workload-body"><div id="workload-names">{"".join(rows)}</div>'
            f'<div id="workload-timeline"><div id="workload-canvas"></div></div></div></details>')


TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")


def render_template(name, values):
    """Return the template file name from the templates folder, with each @@key@@ replaced by values[key]."""
    parts = read_template(name).split("@@")
    # The odd parts are the keys between two @@ marks
    missing = [key for key in parts[1::2] if key not in values]
    if missing:
        raise KeyError(f"no value for {', '.join(missing)} in template {name}")
    return "".join(part if i % 2 == 0 else str(values[part]) for i, part in enumerate(parts))


def read_template(name):
    """Return the text of a file in the templates folder."""
    with open(os.path.join(TEMPLATE_DIR, name), encoding="utf-8", newline="") as f:
        return f.read()


def page_data(*entries):
    """Return the DATA object of the chart page as JavaScript, from (name, value as js_json) pairs."""
    return "{\n" + ",\n".join(f"  {json.dumps(name)}: {value}" for name, value in entries) + "\n}"


def write_gantt_html(scheduled_stories, status_map, dependencies=None, holidays=(), status_colors=None,
                     compare_date=None, snapshots=(), removed=(), icon_images=None, epic_icon_url="",
                     epics_info=None, roadmap_epics=(), epic_order=(), visuals=None, group_by_space=False,
                     keep_story_order=False, team=None, workdays=scheduling.DEFAULT_WORKDAYS, now=None, show_age=True,
                     columns=None, budget=(), budget_statuses=("in development",), workload=None,
                     workload_segments=None, library_files=None):
    """Write a self-contained HTML file with a DHTMLX Gantt chart.

    library_files is {file name: text} of the DHTMLX Gantt library, from library.library_files, which the
    page then has inside it, so it loads nothing from outside. Without it, the page loads the library
    from the DHTMLX CDN, as the demo and the tests do.

    With snapshots from before today, the page can compare the plan with any of them: its list picks
    one, compare_date (a snapshot date) at first. removed (from removed_stories) are the stories that
    are open in an earlier snapshot and no longer in the plan.
    With two or more snapshots, a trend chart of the planned end dates is added below it.
    icon_images is {icon address: data URI} for the issue type icons from Jira. A type
    without an image there is shown with an emoji.
    epics_info is {epic key: {key, name, start, due}} from fetch_epics. roadmap_epics lists
    epics without stories; each is shown as a striped bar from its start to its due date.
    epic_order is the list of epic keys in the order of the epic rows. Epics that are not in it
    come after them.
    With group_by_space, the epics are put under a header row per Jira space, when they are in more
    than one space. epic_order must then list the epics of a space together.
    With keep_story_order, the stories of an epic keep the order of scheduled_stories, such as the
    Jira rank, instead of being sorted by start date. Done stories still come first.
    visuals is the [visuals] of the configuration, from parse_visuals.
    team is the [team] of the configuration. The days off of its members are marked in the date header.
    The today marker is at now, the current time by default.
    With show_age, open stories show the days since they were created in a badge.
    columns is the [columns] of the configuration, from parse_columns.
    budget is the list of budget_series, one per charted epic.
    workload is the workload_days result. With it, a "Workload per developer" section under the chart,
    closed at first, shows a row per member with their available hours. workload_segments, the
    workload_segments result, gives the bar of each row: work, time off and available time on the timeline.
    The stories on the critical path, from critical_path, are marked for the Critical path checkbox.
    """
    # Assign colors to epics
    epics_seen = []
    for s in scheduled_stories:
        if s["epic"] not in epics_seen:
            epics_seen.append(s["epic"])
    # Sort: epic order, done stories first, then by start date or in the given order
    given_position = {id(s): i for i, s in enumerate(scheduled_stories)}

    def story_sort_key(s):
        epic_order = epics_seen.index(s["epic"])
        done = 0 if s.get("progress", status_map.get(s["status"].lower(), 0)) >= 1.0 else 1
        if keep_story_order:
            return (epic_order, done, given_position[id(s)])
        return (epic_order, done, s["start"], s["key"])

    sorted_stories = sorted(scheduled_stories, key=story_sort_key)

    # Collect unknown statuses to warn once per status
    unknown_statuses = set()

    # Build DHTMLX tasks array — create epic parent tasks, then story children
    tasks = []
    epic_task_ids = {}
    task_id = 0
    path = scheduling.critical_path(scheduled_stories)
    scheduled_by_key = {s["key"]: s for s in scheduled_stories}

    # Build epic_name -> epic_key mapping from stories
    epic_name_to_key = {}
    for s in sorted_stories:
        if s["epic"] not in epic_name_to_key and s.get("epic_key"):
            epic_name_to_key[s["epic"]] = s["epic_key"]

    # Order of the epic rows: the epics of epic_order in its order, then the others
    epics_info = epics_info or {}
    roadmap_by_key = {r["key"]: r for r in roadmap_epics}
    key_to_name = {key: name for name, key in epic_name_to_key.items()}
    epic_rows = []
    for key in epic_order:
        if key in key_to_name and ("stories", key_to_name[key]) not in epic_rows:
            epic_rows.append(("stories", key_to_name[key]))
        elif key in roadmap_by_key:
            epic_rows.append(("roadmap", roadmap_by_key[key]))
    epic_rows += [("stories", name) for name in epics_seen if ("stories", name) not in epic_rows]
    # The stories without an epic come first
    if ("stories", issue_data.NO_EPIC) in epic_rows:
        epic_rows.remove(("stories", issue_data.NO_EPIC))
        epic_rows.insert(0, ("stories", issue_data.NO_EPIC))
    row_names = [row if kind == "stories" else row["name"] for kind, row in epic_rows]
    epic_color_map = {name: EPIC_COLORS[i % len(EPIC_COLORS)] for i, name in enumerate(row_names)}

    # The [[badges]] of an epic: pills before its name, so a long name does not push them out of
    # the Story column, and stripes on the left of its row, side by side when several badges have one.
    # Each combination of stripe colors has one CSS class.
    stripe_classes = {}

    def badge_fields(epic_key):
        badges = epics_info.get(epic_key, {}).get("badges", [])
        pills = "".join(
            f"<span class='field-badge' style='--badge-color: {b['color']}' "
            f"title='{html.escape(b['title'])}'>{html.escape(b['text'])}</span>"
            for b in badges)
        stripes = tuple(dict.fromkeys(b["color"] for b in badges if b["stripe"]))
        if stripes and stripes not in stripe_classes:
            stripe_classes[stripes] = f"badge-stripe-{len(stripe_classes)}"
        # The search box also finds an epic by the label and values of its badges, also by the part
        # a badge cuts off. Not by the field name in the tooltip: a word such as "feature" in it
        # would match every epic with that badge.
        search_text = " ".join(b["search"] for b in badges)
        return {"badges_html": pills, "badges_text": search_text, "stripe_class": stripe_classes.get(stripes, "")}

    # A header row per Jira space above its epics, when the epics are in more than one space
    def row_space(kind, row):
        key = row["key"] if kind == "roadmap" else epic_name_to_key.get(row, "")
        return epics_info.get(key, {})

    spaces = {row_space(kind, row).get("space", "") for kind, row in epic_rows if row != issue_data.NO_EPIC} - {""}
    use_spaces = group_by_space and len(spaces) > 1
    # {epic row name: space name} for the table of the trend chart
    epic_spaces = {(row if kind == "stories" else row["name"]): row_space(kind, row).get("space", "")
                   for kind, row in epic_rows if row != issue_data.NO_EPIC} if use_spaces else None
    space_task_ids = {}  # {space name: task id}
    epic_parents = {}    # {epic task id: space task id}

    # Create a parent task per epic
    for kind, row in epic_rows:
        space_info = row_space(kind, row) if use_spaces and row != issue_data.NO_EPIC else {}
        space = space_info.get("space", "")
        if space and space not in space_task_ids:
            task_id += 1
            space_task_ids[space] = task_id
            tasks.append({
                "id": task_id,
                "text": space,
                "effort": "",
                "status": "",
                "color": SPACE_COLOR,
                "type": "project",
                "is_space": True,
                "open": True,
                "icon_url": space_info.get("space_avatar", ""),
                "progress": 0,
            })
        task_id += 1
        if space:
            epic_parents[task_id] = space_task_ids[space]
        if kind == "roadmap":
            # An epic without stories is shown as a striped bar from its start date to its due date in Jira
            first, last = row["start"] or row["due"], row["due"] or row["start"]
            tasks.append({
                "id": task_id,
                "text": row["name"],
                "start_date": first,
                "end_date": (date.fromisoformat(last) + timedelta(days=1)).isoformat(),
                "effort": "",
                "status": "",
                "color": epic_color_map[row["name"]],
                "icon": ISSUE_TYPE_ICONS["epic"],
                "icon_url": epic_icon_url,
                "story_key": row["key"],
                "progress": 0,
                "roadmap": True,
                "is_epic": True,
                "due_date": row["due"],
                **({"parent": epic_parents[task_id]} if task_id in epic_parents else {}),
                **badge_fields(row["key"]),
            })
            continue
        epic_name = row
        epic_task_ids[epic_name] = task_id
        # Compute epic date span, total effort, and progress from its stories
        epic_stories = [s for s in sorted_stories if s["epic"] == epic_name]
        epic_start = min(s["start"] for s in epic_stories)
        epic_end = max(s["end"] for s in epic_stories)
        epic_effort = sum(s.get("effort", 0) for s in epic_stories)
        effort_str = f"{epic_effort:.0f}h" if epic_effort == int(epic_effort) else f"{epic_effort:.1f}h"
        # The total is partly a guess when an open story in the epic has no estimate
        epic_unestimated = any(not st.get("estimated", True)
                               and st.get("progress", status_map.get(st["status"].lower(), 0)) < 1.0
                               for st in epic_stories)
        if epic_unestimated:
            effort_str += "?"

        # Weighted average progress (by total_hours so done stories count fully)
        total_weight = 0
        weighted_progress = 0
        for s in epic_stories:
            progress = s.get("progress", status_map.get(s["status"].lower(), 0))
            weight = s.get("total_hours", 1)
            weighted_progress += progress * weight
            total_weight += weight
        epic_progress = weighted_progress / total_weight if total_weight > 0 else 0

        epic_points = sum(s.get("points") or 0 for s in epic_stories)
        epic_hours_estimate = sum(s.get("hours_estimate") or 0 for s in epic_stories)

        tasks.append({
            "id": task_id,
            "text": epic_name,
            "start_date": epic_start,
            "end_date": epic_end,
            "points": format_points(epic_points) if epic_points else "",
            "hours_estimate": format_hours(epic_hours_estimate) if epic_hours_estimate else "",
            "hours_estimate_value": epic_hours_estimate,
            "effort": effort_str,
            "status": "",
            "color": epic_color_map[epic_name],
            "type": "project",
            "is_epic": True,
            # The stories without an epic are a group, not one piece of work, so the row gets no bar
            "no_bar": epic_name == issue_data.NO_EPIC,
            "open": True,
            "icon": ISSUE_TYPE_ICONS["epic"],
            "unestimated": epic_unestimated,
            "icon_url": epic_icon_url,
            "story_key": epic_name_to_key.get(epic_name, ""),
            "due_date": epics_info.get(epic_name_to_key.get(epic_name, ""), {}).get("due", ""),
            "jira_start_date": epics_info.get(epic_name_to_key.get(epic_name, ""), {}).get("start", ""),
            "progress": epic_progress,
            **({"parent": epic_parents[task_id]} if task_id in epic_parents else {}),
            "hours": epic_effort,
            "points_value": epic_points,
            **badge_fields(epic_name_to_key.get(epic_name, "")),
        })

    # A space row spans the bars of its epics and adds up their hours and points
    for space_id in space_task_ids.values():
        space_task = next(t for t in tasks if t["id"] == space_id)
        epics = [t for t in tasks if t.get("parent") == space_id]
        space_task["start_date"] = min(t["start_date"] for t in epics)
        space_task["end_date"] = max(t["end_date"] for t in epics)
        hours = sum(t.get("hours", 0) for t in epics)
        points = sum(t.get("points_value", 0) for t in epics)
        hours_estimate = sum(t.get("hours_estimate_value", 0) for t in epics)
        unestimated = any(t.get("unestimated") for t in epics)
        space_task["effort"] = (f"{hours:.0f}h" if hours == int(hours) else f"{hours:.1f}h") + ("?" if unestimated else "")
        space_task["points"] = format_points(points) if points else ""
        space_task["hours_estimate"] = format_hours(hours_estimate) if hours_estimate else ""
        space_task["unestimated"] = unestimated

    # Create story tasks as children of their epic
    story_key_to_task_id = {}
    for s in sorted_stories:
        task_id += 1
        story_key_to_task_id[s["key"]] = task_id
        status = s["status"].lower()
        if status not in status_map and status:
            unknown_statuses.add(s["status"])
        progress = s.get("progress", status_map.get(status, 0))

        effort = s.get("effort", 0)
        effort_str = f"{effort:.0f}h" if effort == int(effort) else f"{effort:.1f}h"
        unestimated = not s.get("estimated", True) and progress < 1.0
        if unestimated:
            # The hours come from default_hours, because the story has no estimate in Jira
            effort_str += "?"

        tasks.append({
            "id": task_id,
            "text": f"{s['key']}: {s['title']}",
            "assignee": s["assignee"],
            "auto_assigned": s.get("auto_assigned", False),
            "is_story": True,
            "critical": s["key"] in path,
            "critical_reasons": scheduling.critical_texts(s, scheduled_by_key) if s["key"] in path else [],
            "start_date": s["start"],
            "end_date": s["end"],
            "progress": progress,
            "points": format_points(s.get("points")),
            "points_value": s.get("points") or 0,
            "hours_estimate": format_hours(s["hours_estimate"]) if s.get("hours_estimate") is not None else "",
            "hours_estimate_value": s.get("hours_estimate") or 0,
            "hours": effort,
            "sprint": sprint_number(s.get("sprint", "")),
            "sprint_name": s.get("sprint", ""),
            "effort": effort_str,
            "status": s["status"],
            "color": epic_color_map[s["epic"]],
            "parent": epic_task_ids[s["epic"]],
            "story_key": s["key"],
            "due_date": s.get("due", ""),
            "jira_start_date": s.get("start_date", ""),
            "created": s.get("created", ""),
            # Days since the story was created, only for open stories: a done story stops ageing
            "age_days": scheduling.story_age_days(s.get("created", "")) if progress < 1.0 and show_age else None,
            "implementation_date": s.get("implementation_date", ""),
            "implementation_status": s.get("implementation_status", ""),
            # Working days in the implementation status or a later one, only for open stories
            "implementation_days": (scheduling.implementation_work_days(s.get("implementation_stretches", []), holidays,
                                                             workdays)
                                    if progress < 1.0 else None),
            # True when the story went back to an earlier status in between, so those days don't count
            "implementation_parked": len(s.get("implementation_stretches", [])) > 1,
            # The estimate in working days of 8 hours, to compare with the days in implementation
            "estimate_days": round(s.get("total_hours", 0) / scheduling.HOURS_PER_DAY, 1),
            "time_spent": s.get("time_spent"),
            "icon": issue_type_icon(s.get("issue_type", "")),
            "icon_url": s.get("issue_type_icon_url", ""),
            "unestimated": unestimated,
            # The estimate including the done part, to compare with an earlier plan
            "total_hours": s.get("total_hours", 0),
        })

    # Stories that are open in an earlier plan and no longer in this one, in one group at the end. The page
    # shows those of the compared plan, with their dates and status in that plan.
    if removed:
        task_id += 1
        group_id = task_id
        tasks.append({
            "id": group_id,
            "text": "No longer in the plan",
            "start_date": min(r["start"] for r in removed),
            "end_date": max(r["end"] for r in removed),
            "effort": format_hours(sum(r["remaining_hours"] for r in removed)),
            "status": "",
            "color": "#bbb",
            # Not a "project": that takes its dates from all its stories, also those the page hides
            "type": "task",
            "open": True,
            "progress": 0,
            "removed": True,
        })
        for r in removed:
            task_id += 1
            tasks.append({
                "id": task_id,
                "text": f"{r['key']}: {r['title']} ({r['epic']})",
                "icon": issue_type_icon(r.get("issue_type", "")),
                "icon_url": r.get("issue_type_icon_url", ""),
                "start_date": r["start"],
                "end_date": r["end"],
                "progress": 0,
                "effort": format_hours(r["remaining_hours"]),
                "status": r["status"],
                "color": "#bbb",
                "parent": group_id,
                "story_key": r["key"],
                # Plans from before assignees were stored have none, and such a story is not filtered
                "assignee": r.get("assignee"),
                "removed": True,
            })

    # Build dependency links
    links = []
    if dependencies:
        link_id = 0
        for story_key, dep_keys in dependencies.items():
            if story_key not in story_key_to_task_id:
                continue
            target_id = story_key_to_task_id[story_key]
            for dep_key in dep_keys:
                if dep_key not in story_key_to_task_id:
                    continue
                link_id += 1
                links.append({
                    "id": link_id,
                    "source": story_key_to_task_id[dep_key],
                    "target": target_id,
                    "type": "0",  # finish-to-start
                })

    for name in sorted(unknown_statuses):
        print(f"Warning: status '{name}' not in [statuses], using 0% progress", file=sys.stderr)

    # The workload section under the chart: a row per team member, on the timeline of the chart
    workload_json = js_json(workload_segments or {}, separators=(",", ":"))
    # The budget of max_hours_per_year of each member, for the available hours of the dates in view
    budget_json = js_json({name: budget for name, budget in scheduling.workload_budget(team or {}).items()
                           if name in (workload or {})})
    workload_section = workload_html(workload or {}, team or {})

    # The chart reads every bar date with a time, also those of plans from before bars had times
    for task in tasks:
        for field in ("start_date", "end_date"):
            if task.get(field):
                task[field] = scheduling.parse_moment(task[field]).strftime("%Y-%m-%d %H:%M")
    tasks_json = js_json(tasks, indent=2)
    links_json = js_json(links, indent=2)
    holidays_json = js_json(sorted(d.isoformat() for d in holidays))
    header_visuals = visuals or gantt_config.DEFAULT_VISUALS
    days_off = (days_off_marks(team or {}, holidays, header_visuals["days_off_bar_from"])
                if header_visuals["enable_vacation_banners"] else [])
    days_off_json = js_json(days_off, separators=(",", ":"))
    holiday_icon_json = js_json(header_visuals["holiday_icon"])
    moved_rounding_json = js_json(header_visuals["moved_rounding"])
    # The titles are HTML in the header of the table
    columns = columns or gantt_config.DEFAULT_COLUMNS
    column_titles_json = js_json({name: html.escape(title) for name, title in columns["titles"].items()})
    column_order_json = js_json(columns["gantt"])
    # The workdays as numbers of JavaScript's Date.getDay(), where Sunday is 0
    workdays_json = js_json([(scheduling.DAY_KEYS.index(day) + 1) % 7 for day in workdays])
    icon_images_json = js_json(icon_images or {})
    plans_json = js_json(plan_store.plan_history(snapshots, clock.current_date()), separators=(",", ":"))
    now_json = js_json(scheduling.format_moment(now or clock.current_time()))
    jira_url_json = js_json(jira_api.settings().url)
    compare_date_json = js_json(compare_date)
    trend = trend_html(list(snapshots), epic_color_map, set(holidays), compare_date, epic_spaces, workdays)
    below_chart = below_chart_html(trend, budget_html(budget, budget_statuses), visuals or gantt_config.DEFAULT_VISUALS)

    # The outline of a story or epic that ends after its due date, blinking or not
    visuals = visuals or gantt_config.DEFAULT_VISUALS
    past_due = visuals["past_due_color"]
    behind = visuals["behind_baseline_color"]
    search = visuals["search_color"]
    # The parts of the bars in the workload section; time off is grey by default, as the weekends
    work_color, off_color = visuals["workload_work_color"], visuals["workload_off_color"]
    available_color = visuals["workload_available_color"]
    critical_color = visuals["critical_path_color"]
    behind_css = (f"  .gantt_task_line.change-late {{ box-shadow: 0 0 0 2px {behind}, "
                  f"0 0 6px 3px color-mix(in srgb, {behind} 60%, transparent); }}")
    if visuals["behind_baseline_blink"]:
        behind_css = f"""  .gantt_task_line.change-late {{ box-shadow: 0 0 0 2px {behind}; animation: change-late-glow 0.5s ease-in-out infinite; }}
  @keyframes change-late-glow {{
    0%, 100% {{ box-shadow: 0 0 0 2px {behind}, 0 0 2px 1px color-mix(in srgb, {behind} 30%, transparent); }}
    50% {{ box-shadow: 0 0 0 2px {behind}, 0 0 8px 4px color-mix(in srgb, {behind} 60%, transparent); }}
  }}
  @media (prefers-reduced-motion: reduce) {{
    .gantt_task_line.change-late {{ animation: none; }}
  }}"""
    past_due_css = (f"  .gantt_task_line.due-late {{ box-shadow: 0 0 0 2px {past_due}, "
                    f"0 0 6px 3px color-mix(in srgb, {past_due} 45%, transparent); }}")
    if visuals["past_due_blink"]:
        past_due_css = f"""  .gantt_task_line.due-late {{ box-shadow: 0 0 0 2px {past_due}; animation: due-late-glow 0.5s ease-in-out infinite; }}
  @keyframes due-late-glow {{
    0%, 100% {{ box-shadow: 0 0 0 2px {past_due}, 0 0 2px 1px color-mix(in srgb, {past_due} 30%, transparent); }}
    50% {{ box-shadow: 0 0 0 2px {past_due}, 0 0 8px 4px color-mix(in srgb, {past_due} 60%, transparent); }}
  }}
  @media (prefers-reduced-motion: reduce) {{
    .gantt_task_line.due-late {{ animation: none; }}
  }}"""

    # Each status color has one CSS class, used on the grid row and the timeline row
    status_colors = status_colors or {}
    status_classes = {name: f"status-color-{i}" for i, name in enumerate(status_colors)}
    status_classes_json = js_json(status_classes)
    status_css = "\n".join(
        f"  #gantt_here .gantt_row.{cls}, #gantt_here .gantt_task_row.{cls} {{ background: {status_colors[name]}; }}"
        for name, cls in status_classes.items()
    )
    status_css += "".join(
        # One 4px stripe per color; a wider shadow lies under the narrower ones before it. The padding
        # keeps the icon and name 2px clear of the stripes, as dhtmlx's 6px does for one stripe.
        f"\n  .gantt_row.{cls} .gantt_cell:first-child {{ padding-left: {4 * len(colors) + 2}px; box-shadow: "
        f"{', '.join(f'inset {4 * (i + 1)}px 0 0 {color}' for i, color in enumerate(colors))}; }}"
        for colors, cls in stripe_classes.items()
    )

    if library_files:
        library_css = f"<style>\n{library.inline_css(library_files['dhtmlxgantt.css'])}\n</style>"
        library_js = f"<script>\n{library.inline_js(library_files['dhtmlxgantt.js'])}\n</script>"
    else:
        library_css = f'<link rel="stylesheet" href="{library.LIBRARY_URL}dhtmlxgantt.css">'
        library_js = f'<script src="{library.LIBRARY_URL}dhtmlxgantt.js"></script>'

    print(render_template("gantt.html", dict(
        today=clock.current_date(),
        library_css=library_css,
        library_js=library_js,
        SPACE_COLOR=SPACE_COLOR,
        search=search,
        critical_color=critical_color,
        work_color=work_color,
        off_color=off_color,
        available_color=available_color,
        workload_section=workload_section,
        behind_css=behind_css,
        past_due_css=past_due_css,
        status_css=status_css,
        below_chart=below_chart,
        data=page_data(
        ("workdays", workdays_json),
        ("iconImages", icon_images_json),
        ("movedRounding", moved_rounding_json),
        ("plans", plans_json),
        ("now", now_json),
        ("compareDate", compare_date_json),
        ("jiraUrl", jira_url_json),
        ("columnTitles", column_titles_json),
        ("columnOrder", column_order_json),
        ("holidays", holidays_json),
        ("daysOff", days_off_json),
        ("workload", workload_json),
        ("budget", budget_json),
        ("daysOffBarFrom", js_json(header_visuals["days_off_bar_from"])),
        ("holidayIcon", holiday_icon_json),
        ("statusClasses", status_classes_json),
        ("tasks", tasks_json),
        ("links", links_json),
        ),
        gantt_js=read_template("gantt.js"),
    )))


def csv_cell(value):
    """Return a CSV value that a spreadsheet shows as text: one that starts with =, +, -, @ or a tab or
    return would run as a formula, such as a story titled =HYPERLINK(...), so it gets a ' before it."""
    if not isinstance(value, str):
        return value  # a number, such as -1, stays a number
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def write_html(rows, columns, status_colors=None, titles=None):
    """Write rows as an HTML table with the story ID linked to Jira, each row in the color of its status.

    columns are the names of the columns in their order, and titles maps a name to its title, by default
    COLUMN_TITLES. status_colors maps a lowercase status name to a CSS color; rows of other statuses
    have no color.
    """
    titles = titles or gantt_config.COLUMN_TITLES
    status_colors = status_colors or {}
    status_classes = {name: f"status-color-{i}" for i, name in enumerate(status_colors)}
    print("<!DOCTYPE html>")
    print('<html><head><meta charset="utf-8">')
    print("<style>")
    print("  table { border-collapse: collapse; font-family: sans-serif; }")
    print("  th, td { border: 1px solid #ccc; padding: 6px 12px; text-align: left; }")
    print("  th { background: #f4f4f4; }")
    print("  tr:hover { background: #f9f9f9; }")
    for name, cls in status_classes.items():
        print(f"  tr.{cls} {{ background: {status_colors[name]}; }}")
    print("  a { color: #0052cc; text-decoration: none; }")
    print("  a:hover { text-decoration: underline; }")
    print("</style>")
    print("</head><body>")
    print("<table>")
    print("<tr>" + "".join(f"<th>{html.escape(titles[c])}</th>" for c in columns) + "</tr>")
    for row in rows:
        cls = status_classes.get(str(row.get("status", "")).lower())
        print(f'<tr class="{cls}">' if cls else "<tr>", end="")
        for col in columns:
            val = html.escape(str(row[col]))
            if col == "story_id":
                url = f"{jira_api.settings().url}/browse/{row[col]}"
                print(f'<td><a href="{html.escape(url)}">{val}</a></td>', end="")
            else:
                print(f"<td>{val}</td>", end="")
        print("</tr>")
    print("</table>")
    print("</body></html>")
