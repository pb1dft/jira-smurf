"""The fields command and --generate-config, which write a first gantt.toml from Jira."""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

from . import clock, jira_api, issue_data, scheduling


def discover_fields():
    """Fetch one story with all fields and print numeric fields to help find story points."""
    jql = f"project = {jira_api.settings().project} AND issuetype = Story ORDER BY key ASC"
    issues = jira_api.search_issues(jql, "*all", limit=1)
    if not issues:
        print("No stories found in project.", file=sys.stderr)
        sys.exit(1)

    issue = issues[0]
    print(f"Fields for {issue['key']} — {issue['fields']['summary']}\n", file=sys.stderr)
    print(f"{'Field':<35} {'Value'}", file=sys.stderr)
    print(f"{'-'*35} {'-'*45}", file=sys.stderr)

    for key, val in sorted(issue["fields"].items()):
        if isinstance(val, (int, float)):
            print(f"{key:<35} {val}", file=sys.stderr)
    print(file=sys.stderr)
    print("Set JIRA_STORY_POINTS_FIELD in .env to the field name that contains your story points.", file=sys.stderr)


STORY_POINTS_FIELD_NAMES = ("story points", "story point estimate")


SPRINT_FIELD_TYPE = "com.pyxis.greenhopper.jira:gh-sprint"


STATUS_CATEGORY_PROGRESS = {"new": 0, "done": 100}


def find_story_points_field(jira_fields):
    """Return the (id, name) of the Jira field "Story Points" or "Story point estimate", or None if there is none."""
    for wanted in STORY_POINTS_FIELD_NAMES:
        for field in jira_fields:
            if field.get("name", "").lower() == wanted:
                return field["id"], field["name"]
    return None


def find_sprint_field(jira_fields):
    """Return the (id, name) of the Jira Software sprint field, or of a field named "Sprint", or None if there is none."""
    for field in jira_fields:
        if (field.get("schema") or {}).get("custom") == SPRINT_FIELD_TYPE:
            return field["id"], field["name"]
    for field in jira_fields:
        if field.get("name", "").lower() == "sprint":
            return field["id"], field["name"]
    return None


def toml_string(text):
    """Return text as a quoted TOML string."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def config_text(members, statuses, epics, story_points_field, sprint_field, run_date):
    """Return the text of a gantt.toml for the given team, statuses, epics, story points field and sprint field."""
    lines = [
        f"# This is the planning configuration for jira_smurf.py, made with --generate-config on {run_date}",
        f"# from the Jira project {jira_api.settings().project}. Check each value. gantt.example.toml shows all settings.",
        "",
    ]
    if story_points_field:
        field_id, field_name = story_points_field
        lines += [f"# The story points are in the Jira field {field_id} ({field_name}). Set",
                  f"# JIRA_STORY_POINTS_FIELD={field_id} in .env to use it."]
    else:
        lines += ['# No Jira field named "Story Points" or "Story point estimate" was found. Run',
                  "# `python jira_smurf.py fields` to find the field, and set JIRA_STORY_POINTS_FIELD in .env."]
    if sprint_field:
        field_id, field_name = sprint_field
        lines += [f"# The sprints are in the Jira field {field_id} ({field_name}). Set",
                  f"# JIRA_SPRINT_FIELD={field_id} in .env to use it."]
    else:
        lines += ["# No sprint field was found in Jira, so the Sprint column stays empty. When there is one,",
                  f"# find its ID in /rest/api/{jira_api.api_version()}/field of Jira and set JIRA_SPRINT_FIELD in .env."]
    lines += [
        "",
        f'start_date = "{run_date}"       # first day in the plan, YYYY-MM-DD',
        'workdays = ["mon", "tue", "wed", "thu", "fri"]  # the working days of a normal week',
        "default_hours = 40              # estimate for stories without points",
        'issue_types = ["Story"]         # Jira issue types to plan and count in the velocity; bugs are normally overhead',
        "velocity = 8.0                  # hours per story point; measure it with `python jira_smurf.py velocity`",
        "holidays = []                   # days on which the whole team is unavailable, in YYYY-MM-DD format",
        "",
        "[team]",
    ]
    if members:
        lines += [f"# These are the people assigned to issues of {jira_api.settings().project} in the last {issue_data.TEAM_LOOKBACK_DAYS} days, each",
                  "# with 8 hours on each workday. Remove the people outside the team and add the ones who are missing."]
        for name in members:
            lines += ["", f"[team.{toml_string(name)}]"] + [f"{day} = 8" for day in scheduling.DEFAULT_WORKDAYS]
    else:
        lines += [f"# No one was assigned to issues of {jira_api.settings().project} in the last {issue_data.TEAM_LOOKBACK_DAYS} days. Add each",
                  '# member as [team."Display Name"], with their hours per weekday, such as mon = 8.']
    lines += ["", "[statuses]",
              "# These are the statuses of stories in Jira, as progress percentages: statuses in the To Do category",
              "# are at 0, statuses in the Done category at 100, and the others at 50."]
    lines += [f"{toml_string(name)} = {STATUS_CATEGORY_PROGRESS.get(category, 50)}" for name, category in statuses]
    lines += ["", "[epics]"]
    if epics:
        lines.append(f"# These are the epics of {jira_api.settings().project} that are not done, in Jira rank order.")
        lines += [f"[epics.{key}] # {' '.join(summary.split())}" for key, summary in epics]
    else:
        lines.append(f"# {jira_api.settings().project} has no epics that are not done. Add them as [epics.KEY].")
    return "\n".join(lines) + "\n"


def generate_config(path):
    """Write a planning configuration to path with the team, statuses, open epics, story points field and sprint field from Jira.

    Stops with an error when path already exists, so an existing configuration is never overwritten.
    """
    if os.path.exists(path):
        print(f"Error: {path} already exists. Move it away or give another file name, such as "
              f"--generate-config new.toml", file=sys.stderr)
        sys.exit(1)
    print(f"Fetching the team, statuses, open epics and fields of {jira_api.settings().project}...", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=jira_api.PARALLEL_CALLS) as pool:
        members = pool.submit(issue_data.fetch_recent_assignees)
        statuses = pool.submit(issue_data.fetch_project_statuses)
        epics = pool.submit(issue_data.fetch_open_epics)
        jira_fields = pool.submit(issue_data.fetch_jira_fields)
        members, statuses, epics = members.result(), statuses.result(), epics.result()
        story_points_field = find_story_points_field(jira_fields.result())
        sprint_field = find_sprint_field(jira_fields.result())
    text = config_text(members, statuses, epics, story_points_field, sprint_field, clock.current_date().isoformat())
    try:
        # Mode "x" fails when the file was created after the check above
        with open(path, "x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError:
        print(f"Error: {path} already exists, so it was not overwritten", file=sys.stderr)
        sys.exit(1)
    print(f"Wrote {path} with {len(members)} team {'member' if len(members) == 1 else 'members'}, "
          f"{len(statuses)} statuses and {len(epics)} open {'epic' if len(epics) == 1 else 'epics'}", file=sys.stderr)
    if not members:
        print(f"Warning: add the team members to [team] in {path} before you use it", file=sys.stderr)
    if story_points_field:
        print(f"Set JIRA_STORY_POINTS_FIELD={story_points_field[0]} in .env for the story points.", file=sys.stderr)
    if sprint_field:
        print(f"Set JIRA_SPRINT_FIELD={sprint_field[0]} in .env for the sprints.", file=sys.stderr)
