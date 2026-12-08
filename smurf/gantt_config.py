"""The gantt.toml configuration: GanttConfig and the parsers of its settings."""

import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import date, timedelta
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from . import jira_api, scheduling

DEFAULT_HOURS = 40  # the estimate of an issue without points and without an Original estimate
# These are the settings of gantt.toml that come before the first [section] line
TOP_LEVEL_SETTINGS = ("start_date", "workdays", "holidays", "auto_assign", "default_hours", "velocity",
                      "estimate_source", "work_starts_at", "progress_from_time_spent",
                      "implementation_status", "include_open_sprints", "include_future_sprints", "use_backlog_order",
                      "group_by_space", "show_age", "issue_types", "dependency_links", "budget_statuses", "exclude",
                      "epics_from_jira", "components", "max_hours_per_year")


@dataclass
class GanttConfig:
    start_date: date
    team: dict  # {name: {mon: N, tue: N, ..., days_off: {date, ...}}}
    stories: list  # [key, ...] — ordered list of story keys
    epics: list  # [key, ...] — ordered list of epic keys
    epics_from_jira: bool  # also plan every open epic of the project, after those of [epics], in Jira rank order
    statuses: dict  # {lowercase_name: progress_0_to_1}
    default_hours: float  # the hours of an issue without an estimate whose type is not in default_hours_by_type
    default_hours_by_type: dict  # {lowercase issue type: hours}, from a default_hours table
    velocity: float
    estimate_source: str  # "points" or "hours": the estimate that is used when a story has both
    dependencies: dict  # {story_key: [dep_key, ...]}
    include_open_sprints: bool
    include_future_sprints: bool
    holidays: set  # {date, ...} — days off for the whole team
    status_colors: dict  # {lowercase_name: css_color}
    work_start_progress: float  # progress of the status where work on a story starts, 0 if not set
    progress_from_time_spent: bool  # the progress of an open story is its time spent in Jira, when it has some
    use_backlog_order: bool  # schedule stories in Jira backlog order instead of the order of the configuration file
    group_by_space: bool  # with use_backlog_order, put the epics under a header row per Jira space
    issue_types: tuple  # the Jira issue types that are planned and counted in the velocity, such as ("Story",)
    components: tuple  # Jira components; stories from epics and sprints need one of them. Empty: no filter
    dependency_links: list  # lowercase names of Jira link types that make a story wait for another
    auto_assign: bool  # give stories without a team member to the team; if False, plan them under "Unassigned"
    implementation_status: str  # status where open stories show their days of work in a badge, "" if not set
    show_age: bool  # open stories show the days since they were created in a badge
    budget_statuses: tuple  # lowercase Jira statuses of the epics that get a budget chart, such as ("in development",)
    columns: dict  # {gantt, export, titles}: the columns of the chart and the exports, and their titles
    exclude: list  # [key or project key, ...] — uppercase; stories that match are left out of the chart
    badges: list  # [{field, label, color, stripe}, ...] — badges on epic rows where a Jira field is set
    visuals: dict  # {past_due_blink, past_due_color, behind_baseline_blink, behind_baseline_color, search_color, critical_path_color, ...}
    workdays: tuple
    max_hours_per_year: float = 0  # budget of hours a member works in a year, for the workload section only; 0 for none


def is_hours_budget(value):
    """Return True if value is a valid max_hours_per_year: a finite number of 0 or more, not true or false."""
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and value >= 0)


def is_excluded(key, exclude):
    """Return True if the issue key matches an entry of exclude.

    An entry with a number, such as "ACME-123", matches that one key. An entry without one,
    such as "ACME", matches every key of that project.
    """
    key = key.upper()
    project = key.rsplit("-", 1)[0]
    return any(key == entry or project == entry for entry in exclude)


def parse_dates(setting, values, path):
    """Return a list of dates as a set of dates.

    Each entry is a TOML date, a "YYYY-MM-DD" string, or a "YYYY-MM-DD to YYYY-MM-DD"
    range that includes both ends.
    """
    if not isinstance(values, list):
        print(f"Error: {setting} in {path} must be a list of dates", file=sys.stderr)
        sys.exit(1)
    result = set()
    for day in values:
        if isinstance(day, date):
            result.add(day)
            continue
        try:
            first, _, last = day.partition(" to ")
            first = date.fromisoformat(first.strip())
            last = date.fromisoformat(last.strip()) if last else first
        except (AttributeError, ValueError):
            print(f"Error: '{day}' in {setting} in {path} must be YYYY-MM-DD "
                  f"or YYYY-MM-DD to YYYY-MM-DD", file=sys.stderr)
            sys.exit(1)
        if last < first:
            print(f"Error: '{day}' in {setting} in {path} ends before it starts", file=sys.stderr)
            sys.exit(1)
        result.update(first + timedelta(days=i) for i in range((last - first).days + 1))
    return result


def parse_periods(name, values, path):
    """Return the in_team periods of a team member as a list of (first day, last day), or None.

    Each entry is "YYYY-MM-DD to YYYY-MM-DD". Either side may be empty, which leaves the period
    open on that side. None means the member has no in_team setting.
    """
    if values is None:
        return None
    if not isinstance(values, list) or not values:
        print(f"Error: 'in_team' for team member '{name}' in {path} must be a list of periods", file=sys.stderr)
        sys.exit(1)
    periods = []
    for value in values:
        parts = value.split("to") if isinstance(value, str) else []
        try:
            if len(parts) != 2:
                raise ValueError
            first, last = (date.fromisoformat(part.strip()) if part.strip() else None for part in parts)
            if (first is None and last is None) or (first and last and last < first):
                raise ValueError
        except ValueError:
            print(f"Error: '{value}' in 'in_team' for team member '{name}' must be "
                  f"\"YYYY-MM-DD to YYYY-MM-DD\", \"YYYY-MM-DD to\" or \"to YYYY-MM-DD\"", file=sys.stderr)
            sys.exit(1)
        periods.append((first, last))
    return periods


def misplaced_settings(raw):
    """Return (section, name) for each top-level setting that a TOML file has inside a section."""
    return [(section, name) for section, values in raw.items() if isinstance(values, dict)
            for name in values if name in TOP_LEVEL_SETTINGS]


def load_gantt_config(path="gantt.toml"):
    """Parse and validate gantt.toml config file."""
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        print(f"Error: {path} not found. Create it with [team] and [stories] sections.", file=sys.stderr)
        sys.exit(1)

    # TOML puts every line after a [section] line into that section, so a top-level setting below one is lost
    misplaced = misplaced_settings(raw)
    for section, name in misplaced:
        print(f"Error: '{name}' is inside [{section}] in {path}, because that section starts above it. "
              f"Move '{name}' above the first [section] line of the file.", file=sys.stderr)
    if any(section == "default_hours" for section, _ in misplaced):
        print("Or write the hours per issue type as top-level lines, such as default_hours.Bug = 8, "
              "in place of the [default_hours] section.", file=sys.stderr)
    if misplaced:
        sys.exit(1)

    # Validate start_date
    start_str = raw.get("start_date")
    if not start_str:
        print(f"Error: 'start_date' missing in {path}", file=sys.stderr)
        sys.exit(1)
    try:
        start = date.fromisoformat(start_str)
    except ValueError:
        print(f"Error: 'start_date' must be YYYY-MM-DD, got '{start_str}'", file=sys.stderr)
        sys.exit(1)

    # The working days of a normal week
    workdays = raw.get("workdays", list(scheduling.DEFAULT_WORKDAYS))
    if (not isinstance(workdays, list) or not workdays or len(set(workdays)) != len(workdays)
            or not all(day in scheduling.DAY_KEYS for day in workdays)):
        print(f"Error: 'workdays' must be a list of different days from {', '.join(map(repr, scheduling.DAY_KEYS))}, "
              f"got {workdays!r}", file=sys.stderr)
        sys.exit(1)
    workdays = tuple(day for day in scheduling.DAY_KEYS if day in workdays)

    # Warn and move a start date that is not a workday to the next workday
    if scheduling.DAY_KEYS[start.weekday()] not in workdays:
        first = start
        while scheduling.DAY_KEYS[start.weekday()] not in workdays:
            start += timedelta(days=1)
        print(f"Warning: start_date {first} is not a workday, moving it to {start}", file=sys.stderr)

    # Holidays are days off for the whole team
    holidays = parse_dates("'holidays'", raw.get("holidays", []), path)

    # Without auto-assign, stories without a team member are not given to the team
    auto_assign_team = raw.get("auto_assign", True)
    if not isinstance(auto_assign_team, bool):
        print(f"Error: 'auto_assign' must be true or false, got {auto_assign_team!r}", file=sys.stderr)
        sys.exit(1)

    # Validate team
    team = raw.get("team", {})
    if not team:
        print(f"Error: [team] section missing or empty in {path}", file=sys.stderr)
        sys.exit(1)
    # The budget of hours a member works in a year, only for the available hours of the workload section;
    # it does not change the plan
    max_hours_per_year = raw.get("max_hours_per_year", 0)
    if not is_hours_budget(max_hours_per_year):
        print(f"Error: 'max_hours_per_year' must be a number of hours, such as 1646, or 0 for no budget, "
              f"got {max_hours_per_year!r}", file=sys.stderr)
        sys.exit(1)
    for name, avail in team.items():
        auto_assign = avail.get("auto_assign", True)
        if not isinstance(auto_assign, bool):
            print(f"Error: 'auto_assign' for team member '{name}' must be true or false, got {auto_assign!r}", file=sys.stderr)
            sys.exit(1)
        days_off = parse_dates(f"'days_off' for team member '{name}'", avail.get("days_off", []), path)
        avail["own_days_off"] = days_off  # without the holidays, for the marks in the date header
        avail["days_off"] = days_off | holidays
        avail["in_team"] = parse_periods(name, avail.get("in_team"), path)
        # A member's own max_hours_per_year, such as that of a part-timer, wins over the global one
        member_max = avail.get("max_hours_per_year", max_hours_per_year)
        if not is_hours_budget(member_max):
            print(f"Error: 'max_hours_per_year' for team member '{name}' must be a number of hours, such as 1317, "
                  f"or 0 for no budget, got {member_max!r}", file=sys.stderr)
            sys.exit(1)
        avail.pop("max_hours_per_year", None)
        if member_max:
            # Only for the workload section, see scheduling.workload_budget; the plan keeps the member's hours
            avail["max_hours_per_year"] = member_max
        if auto_assign and not scheduling.has_working_hours(avail):
            print(f"Error: team member '{name}' has no working hours configured. "
                  f"Add hours or set auto_assign = false", file=sys.stderr)
            sys.exit(1)
    if auto_assign_team and not any(avail.get("auto_assign", True) for avail in team.values()):
        print(f"Error: no team member in {path} has auto_assign enabled", file=sys.stderr)
        sys.exit(1)

    # Global scheduling settings
    # default_hours is a number for every issue type, or a table of hours per issue type with "default" for the rest
    default_hours_raw = raw.get("default_hours", DEFAULT_HOURS)
    hours_table = default_hours_raw if isinstance(default_hours_raw, dict) else {"default": default_hours_raw}
    if not hours_table or not all(isinstance(hours, (int, float)) and not isinstance(hours, bool) and hours > 0
                                  for hours in hours_table.values()):
        print(f"Error: 'default_hours' must be a number of hours > 0, or a table of issue types with hours > 0 "
              f"such as default_hours.Bug = 8, got {default_hours_raw!r}", file=sys.stderr)
        sys.exit(1)
    hours_table = {name.lower(): hours for name, hours in hours_table.items()}
    default_hours = hours_table.pop("default", DEFAULT_HOURS)
    default_hours_by_type = hours_table
    velocity = raw.get("velocity", 8.0)
    if velocity <= 0:
        print("Error: 'velocity' must be > 0", file=sys.stderr)
        sys.exit(1)
    estimate_source = raw.get("estimate_source", "points")
    if estimate_source not in ("points", "hours"):
        print(f"Error: 'estimate_source' must be \"points\" or \"hours\", got {estimate_source!r}", file=sys.stderr)
        sys.exit(1)

    # Parse optional [statuses] section — maps status name to progress %
    statuses_raw = raw.get("statuses", {})
    statuses = {name.lower(): val / 100.0 for name, val in statuses_raw.items()}
    for name, val in statuses_raw.items():
        if not (0 <= val <= 100):
            print(f"Error: status '{name}' progress must be 0–100, got {val}", file=sys.stderr)
            sys.exit(1)

    # This is the optional status where work on a story starts, used for the dates of done stories
    work_starts_at = raw.get("work_starts_at")
    work_start_progress = 0.0
    if work_starts_at is not None:
        if not isinstance(work_starts_at, str) or work_starts_at.lower() not in statuses:
            print(f"Error: 'work_starts_at' must be a status from [statuses], got {work_starts_at!r}", file=sys.stderr)
            sys.exit(1)
        work_start_progress = statuses[work_starts_at.lower()]

    # With progress_from_time_spent, the progress of an open story comes from the hours logged on it
    progress_from_time_spent = raw.get("progress_from_time_spent", False)
    if not isinstance(progress_from_time_spent, bool):
        print(f"Error: 'progress_from_time_spent' must be true or false, got {progress_from_time_spent!r}",
              file=sys.stderr)
        sys.exit(1)

    # This is the optional status where open stories show their days of work in a badge
    implementation_status = raw.get("implementation_status")
    if implementation_status is not None:
        if not isinstance(implementation_status, str) or implementation_status.lower() not in statuses:
            print(f"Error: 'implementation_status' must be a status from [statuses], got {implementation_status!r}",
                  file=sys.stderr)
            sys.exit(1)

    # Parse optional [status_colors] section — maps status name to a row background color
    status_colors_raw = raw.get("status_colors", {})
    if not isinstance(status_colors_raw, dict):
        print(f"Error: [status_colors] in {path} must be a table", file=sys.stderr)
        sys.exit(1)
    for name, color in status_colors_raw.items():
        if not is_css_color(color):
            print(f"Error: color for status '{name}' must be a CSS color such as \"#ffcccc\", got {color!r}",
                  file=sys.stderr)
            sys.exit(1)
    status_colors = {name.lower(): color for name, color in status_colors_raw.items()}

    # Parse optional [epics] section
    # Keys are written as Jira gives them, such as SHOP-12, so " shop-12" matches too
    epics_raw = raw.get("epics", {})
    jira_api.check_issue_keys(epics_raw, "[epics]", path)
    epic_keys = list(dict.fromkeys(key.strip().upper() for key in epics_raw))

    # Parse optional [stories] section
    stories_raw = raw.get("stories", {})
    jira_api.check_issue_keys(stories_raw, "[stories]", path)
    story_keys = list(dict.fromkeys(key.strip().upper() for key in stories_raw))

    # Parse optional depends_on from story sub-tables: one key or a list of keys
    dependencies = {}
    for key, val in stories_raw.items():
        if isinstance(val, dict) and val.get("depends_on"):
            others = val["depends_on"]
            others = [others] if isinstance(others, str) else others
            if not isinstance(others, list):
                print(f"Error: depends_on of {key} in {path} must be a key or a list of keys, "
                      f"such as [\"SHOP-1\"]", file=sys.stderr)
                sys.exit(1)
            jira_api.check_issue_keys(others, f"depends_on of {key}", path)
            dependencies[key.strip().upper()] = [other.strip().upper() for other in others]

    include_open_sprints = raw.get("include_open_sprints", False)
    include_future_sprints = raw.get("include_future_sprints", False)
    epics_from_jira = raw.get("epics_from_jira", False)
    if not isinstance(epics_from_jira, bool):
        print(f"Error: 'epics_from_jira' must be true or false, got {epics_from_jira!r}", file=sys.stderr)
        sys.exit(1)
    use_backlog_order = raw.get("use_backlog_order", False)
    group_by_space = raw.get("group_by_space", True)
    show_age = raw.get("show_age", True)
    components = raw.get("components", [])
    if not isinstance(components, list) or not all(isinstance(name, str) and name.strip() for name in components):
        print(f"Error: 'components' must be a list of Jira component names such as [\"Checkout\"], "
              f"got {components!r}", file=sys.stderr)
        sys.exit(1)
    issue_types = raw.get("issue_types", list(jira_api.DEFAULT_ISSUE_TYPES))
    if (not isinstance(issue_types, list) or not issue_types
            or not all(isinstance(name, str) and name.strip() for name in issue_types)):
        print(f"Error: 'issue_types' must be a list of Jira issue type names such as [\"Story\", \"Bug\"], "
              f"got {issue_types!r}", file=sys.stderr)
        sys.exit(1)
    planned_types = {name.strip().lower() for name in issue_types}
    for name in default_hours_raw if isinstance(default_hours_raw, dict) else ():
        if name.lower() != "default" and name.lower() not in planned_types:
            print(f"Warning: issue type {name!r} of 'default_hours' is not in 'issue_types', so only "
                  f"issues of that type listed under [stories] use its hours", file=sys.stderr)
    dependency_links = raw.get("dependency_links", ["Blocks"])
    if not isinstance(dependency_links, list) or not all(isinstance(name, str) for name in dependency_links):
        print(f"Error: 'dependency_links' must be a list of Jira link type names, got {dependency_links!r}",
              file=sys.stderr)
        sys.exit(1)
    for name, val in (("include_open_sprints", include_open_sprints),
                      ("include_future_sprints", include_future_sprints),
                      ("use_backlog_order", use_backlog_order),
                      ("group_by_space", group_by_space),
                      ("show_age", show_age)):
        if not isinstance(val, bool):
            print(f"Error: '{name}' must be true or false, got {val!r}", file=sys.stderr)
            sys.exit(1)

    budget_statuses = raw.get("budget_statuses", ["In Development"])
    if (not isinstance(budget_statuses, list)
            or not all(isinstance(name, str) and name.strip() for name in budget_statuses)):
        print(f"Error: 'budget_statuses' must be a list of Jira status names such as [\"In Development\"], "
              f"got {budget_statuses!r}", file=sys.stderr)
        sys.exit(1)

    # Stories or whole projects to leave out of the chart, such as issues of another team
    exclude = raw.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(entry, str) and entry.strip() for entry in exclude):
        print(f"Error: 'exclude' must be a list of issue keys or project keys, got {exclude!r}", file=sys.stderr)
        sys.exit(1)

    badges = parse_badges(raw.get("badges", []), path)
    visuals = parse_visuals(raw.get("visuals", {}), path)
    columns = parse_columns(raw.get("columns", {}), path)

    if (not epic_keys and not story_keys and not include_open_sprints and not include_future_sprints
            and not epics_from_jira):
        print(f"Error: [epics] and [stories] are missing or empty in {path}, "
              f"no sprints are included and epics_from_jira is false", file=sys.stderr)
        sys.exit(1)

    return GanttConfig(start_date=start, team=team, stories=story_keys,
                       epics=epic_keys, epics_from_jira=epics_from_jira, statuses=statuses,
                       default_hours=default_hours, default_hours_by_type=default_hours_by_type, velocity=velocity, estimate_source=estimate_source,
                       dependencies=dependencies,
                       include_open_sprints=include_open_sprints,
                       include_future_sprints=include_future_sprints,
                       holidays=holidays,
                       status_colors=status_colors,
                       work_start_progress=work_start_progress,
                       progress_from_time_spent=progress_from_time_spent,
                       use_backlog_order=use_backlog_order,
                       group_by_space=group_by_space,
                       issue_types=tuple(name.strip() for name in issue_types),
                       components=tuple(name.strip() for name in components),
                       dependency_links=[name.lower() for name in dependency_links],
                       auto_assign=auto_assign_team,
                       implementation_status=implementation_status or "",
                       show_age=show_age,
                       budget_statuses=tuple(name.strip().lower() for name in budget_statuses),
                       columns=columns,
                       exclude=[entry.strip().upper() for entry in exclude],
                       badges=badges,
                       visuals=visuals,
                       workdays=workdays, max_hours_per_year=max_hours_per_year)


DEFAULT_BADGE_COLOR = "#d9a520"


# Without 'values', a badge ignores these field values, so a Yes/No select set to "No"
# or a number field set to 0 gives no badge
NO_BADGE_VALUES = {"no", "false", "0"}


def is_css_color(value):
    """Return True if value looks like a CSS color, such as "#ffcccc" or "rgb(1, 2, 3)"."""
    return isinstance(value, str) and re.fullmatch(r"[#\w(),.%\s]+", value) is not None


def parse_badges(badges_raw, path):
    """Return the [[badges]] of the configuration as [{field, label, color, stripe, values}, ...].

    Each badge marks the epic rows where a Jira field, such as a "Paid Feature" checkbox, has a value.
    values are the lowercase field values that give the badge, or [] for any value but "No", "False" or 0.
    """
    if not isinstance(badges_raw, list) or not all(isinstance(b, dict) for b in badges_raw):
        print(f"Error: badges in {path} must be a list of [[badges]] tables", file=sys.stderr)
        sys.exit(1)
    badges = []
    for i, badge in enumerate(badges_raw, 1):
        unknown = set(badge) - {"field", "label", "color", "stripe", "values"}
        if unknown:
            print(f"Error: [[badges]] number {i} in {path} has unknown settings: {', '.join(sorted(unknown))}",
                  file=sys.stderr)
            sys.exit(1)
        field = badge.get("field")
        if not isinstance(field, str) or not re.fullmatch(r"\w+", field.strip()):
            print(f"Error: [[badges]] number {i} in {path} needs a field ID such as \"customfield_10410\", "
                  f"got {field!r}", file=sys.stderr)
            sys.exit(1)
        label = badge.get("label", "")
        if not isinstance(label, str):
            print(f"Error: 'label' of badge {field} must be text, got {label!r}", file=sys.stderr)
            sys.exit(1)
        color = badge.get("color", DEFAULT_BADGE_COLOR)
        if not is_css_color(color):
            print(f"Error: 'color' of badge {field} must be a CSS color such as \"#d9a520\", got {color!r}",
                  file=sys.stderr)
            sys.exit(1)
        stripe = badge.get("stripe", False)
        if not isinstance(stripe, bool):
            print(f"Error: 'stripe' of badge {field} must be true or false, got {stripe!r}", file=sys.stderr)
            sys.exit(1)
        values = badge.get("values", [])
        if "values" in badge and values == []:
            # Not "any value", which is what leaving 'values' out means
            print(f"Error: 'values' of badge {field} is empty, so no value could give the badge. "
                  f"List the values that give it, or leave 'values' out for any value", file=sys.stderr)
            sys.exit(1)
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            print(f"Error: 'values' of badge {field} must be a list of texts such as [\"Yes\"], got {values!r}",
                  file=sys.stderr)
            sys.exit(1)
        badges.append({"field": field.strip(), "label": label.strip(), "color": color, "stripe": stripe,
                       "values": [v.strip().lower() for v in values]})
    return badges


# The workload colors are the green and the red of MEMBER_COLORS
DEFAULT_VISUALS = {"past_due_blink": True, "past_due_color": "#d62728",
                   "behind_baseline_blink": False, "behind_baseline_color": "#f2c200", "search_color": "#9c27b0",
                   "critical_path_color": "#1a1a1a",
                   "days_off_bar_from": 5, "holiday_icon": "flag", "enable_vacation_banners": True,
                   "moved_rounding": 1, "show_trend": True, "show_budget": True,
                   "show_workload": True, "workload_work_color": "#59a14f", "workload_off_color": "#f0f0f0",
                   "workload_available_color": "#e15759"}


HOLIDAY_ICONS = ("flag", "star", "calendar", "dot", "text", "none")


def parse_visuals(visuals_raw, path):
    """Return the [visuals] of the configuration as {past_due_blink, past_due_color, behind_baseline_blink,
    behind_baseline_color, search_color, critical_path_color, days_off_bar_from, holiday_icon,
    enable_vacation_banners, moved_rounding, show_trend, show_budget, show_workload, workload_work_color,
    workload_off_color, workload_available_color}.

    Each setting is optional and has the value of DEFAULT_VISUALS when it is left out.
    """
    if not isinstance(visuals_raw, dict):
        print(f"Error: [visuals] in {path} must be a table", file=sys.stderr)
        sys.exit(1)
    unknown = set(visuals_raw) - set(DEFAULT_VISUALS)
    if unknown:
        print(f"Error: [visuals] in {path} has unknown settings: {', '.join(sorted(unknown))}", file=sys.stderr)
        sys.exit(1)
    visuals = dict(DEFAULT_VISUALS, **visuals_raw)
    for name in ("past_due_blink", "behind_baseline_blink", "enable_vacation_banners",
                 "show_trend", "show_budget", "show_workload"):
        if not isinstance(visuals[name], bool):
            print(f"Error: '{name}' in [visuals] must be true or false, got {visuals[name]!r}", file=sys.stderr)
            sys.exit(1)
    for name in ("past_due_color", "behind_baseline_color", "search_color", "critical_path_color",
                 "workload_work_color", "workload_off_color", "workload_available_color"):
        if not is_css_color(visuals[name]):
            print(f"Error: '{name}' in [visuals] must be a CSS color such as \"{DEFAULT_VISUALS[name]}\", "
                  f"got {visuals[name]!r}", file=sys.stderr)
            sys.exit(1)
    bar_from = visuals["days_off_bar_from"]
    if isinstance(bar_from, bool) or not isinstance(bar_from, int) or bar_from < 1:
        print(f"Error: 'days_off_bar_from' in [visuals] must be a whole number of 1 or more, got {bar_from!r}",
              file=sys.stderr)
        sys.exit(1)
    if visuals["holiday_icon"] not in HOLIDAY_ICONS:
        print(f"Error: 'holiday_icon' in [visuals] must be one of {', '.join(map(repr, HOLIDAY_ICONS))}, "
              f"got {visuals['holiday_icon']!r}", file=sys.stderr)
        sys.exit(1)
    rounding = visuals["moved_rounding"]
    if isinstance(rounding, bool) or not isinstance(rounding, (int, float)) or rounding <= 0:
        print(f"Error: 'moved_rounding' in [visuals] must be a number of working days above 0, such as 1 or 0.1, "
              f"got {rounding!r}", file=sys.stderr)
        sys.exit(1)
    return visuals


# These are the columns the chart can show after the Story column, and those of the CSV and HTML exports
GANTT_COLUMNS = ("status", "points", "hours", "sprint", "assignee", "due", "start", "end", "remaining")


DEFAULT_GANTT_COLUMNS = ["status", "points", "sprint"]


EXPORT_COLUMNS = ("epic", "sprint", "story_id", "title", "points", "hours", "status", "assignee")


DEFAULT_EXPORT_COLUMNS = ["epic", "sprint", "story_id", "title", "points", "status", "assignee"]


COLUMN_TITLES = {"story": "Story", "status": "Status", "points": "Points", "hours": "Hours", "sprint": "Sprint",
                 "assignee": "Assignee", "due": "Due", "start": "Start", "end": "End", "remaining": "Remaining",
                 "moved": "Moved", "epic": "Epic", "story_id": "Story ID", "title": "Title"}


OLD_COLUMN_SETTINGS = ("status", "points", "sprint")


def parse_column_list(value, setting, allowed, path):
    """Return the column names of the gantt or export setting of [columns], or exit with an error."""
    if (not isinstance(value, list) or not all(isinstance(name, str) for name in value)
            or len(set(value)) != len(value)):
        print(f"Error: '{setting}' in [columns] of {path} must be a list of different column names, "
              f"got {value!r}", file=sys.stderr)
        sys.exit(1)
    unknown = [name for name in value if name not in allowed]
    if unknown:
        print(f"Error: '{setting}' in [columns] of {path} has unknown columns: {', '.join(unknown)}. "
              f"Choose from {', '.join(allowed)}", file=sys.stderr)
        sys.exit(1)
    return list(value)


def parse_columns(columns_raw, path):
    """Return the [columns] of the configuration as {gantt, export, titles}.

    gantt and export are the column names of the chart and of the exports, in their order. titles has
    the title of every column. The old settings status, points and sprint, each a title or false, still
    work: a title renames the column and false leaves it out of the chart.
    """
    if not isinstance(columns_raw, dict):
        print(f"Error: [columns] in {path} must be a table", file=sys.stderr)
        sys.exit(1)
    unknown = set(columns_raw) - {"gantt", "export", "titles", *OLD_COLUMN_SETTINGS}
    if unknown:
        print(f"Error: [columns] in {path} has unknown settings: {', '.join(sorted(unknown))}", file=sys.stderr)
        sys.exit(1)
    gantt = parse_column_list(columns_raw.get("gantt", DEFAULT_GANTT_COLUMNS), "gantt", GANTT_COLUMNS, path)
    export = parse_column_list(columns_raw.get("export", DEFAULT_EXPORT_COLUMNS), "export", EXPORT_COLUMNS, path)
    titles_raw = columns_raw.get("titles", {})
    if not isinstance(titles_raw, dict):
        print(f"Error: 'titles' in [columns] of {path} must be a table such as {{ points = \"Hours\" }}",
              file=sys.stderr)
        sys.exit(1)
    titles = {}
    for name, title in titles_raw.items():
        if name not in COLUMN_TITLES:
            print(f"Error: 'titles' in [columns] of {path} has an unknown column: {name}. "
                  f"Choose from {', '.join(COLUMN_TITLES)}", file=sys.stderr)
            sys.exit(1)
        if not (isinstance(title, str) and title.strip()):
            print(f"Error: the title of '{name}' in [columns] of {path} must be a text, got {title!r}",
                  file=sys.stderr)
            sys.exit(1)
        titles[name] = title.strip()

    old = {name: columns_raw[name] for name in OLD_COLUMN_SETTINGS if name in columns_raw}
    for name, title in old.items():
        if title is False:
            gantt = [column for column in gantt if column != name]
        elif isinstance(title, str) and title.strip():
            titles.setdefault(name, title.strip())
        else:
            print(f"Error: '{name}' in [columns] of {path} must be a title such as \"{COLUMN_TITLES[name]}\", "
                  f"or false to hide the column, got {title!r}", file=sys.stderr)
            sys.exit(1)
    if old:
        renamed = ", ".join(f'{name} = "{titles[name]}"' for name, title in old.items() if title is not False)
        print(f"Warning: status, points and sprint in [columns] of {path} are replaced by gantt and titles. "
              f"Write instead:\n  gantt = {json.dumps(gantt)}" + (f"\n  titles = {{ {renamed} }}" if renamed else ""),
              file=sys.stderr)
    return {"gantt": gantt, "export": export, "titles": dict(COLUMN_TITLES, **titles)}


DEFAULT_COLUMNS = parse_columns({}, "")
