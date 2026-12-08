"""Fetching issues from Jira and reading their fields: stories, epics, sprints, status changes, worklogs and icons."""

import base64
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

from . import jira_api, gantt_config


def epic_key_of(fields):
    """Return the key of the epic of a story, or "" when it has none.

    In Jira Cloud the epic is the parent of the story, or in older company-managed projects its
    Epic Link. On Data Center it is always the Epic Link; a parent there is the story of a sub-task.
    """
    parent = fields.get("parent") if jira_api.is_cloud() else None
    if parent:
        return parent.get("key", "")
    field = jira_api.epic_link_field()
    return (fields.get(field) or "") if field else ""


def with_epic_link(fields):
    """Return the comma-separated Jira fields with the Epic Link field added, when Jira has one."""
    return f"{fields},{jira_api.epic_link_field()}" if jira_api.epic_link_field() else fields


def fetch_stories():
    """Fetch all stories for the project."""
    jql = f"project = {jira_api.settings().project} AND issuetype = Story ORDER BY key ASC"
    return jira_api.search_issues(jql, story_fields())


# Name of the group of stories that do not belong to an epic
NO_EPIC = "(No Epic)"


def resolve_epic_name(issue):
    """Return the name of the epic that a story belongs to, or "(No Epic)"."""
    fields = issue["fields"]

    # Team-managed projects in Jira Cloud: the epic is the parent issue, with its summary
    parent = fields.get("parent") if jira_api.is_cloud() else None
    if parent:
        name = (parent.get("fields") or {}).get("summary")
        if name:
            return name

    # Company-managed projects and Data Center: the Epic Link field holds the epic key
    epic_key = epic_key_of(fields)
    if epic_key:
        try:
            epic = jira_api.jira_get(f"issue/{epic_key}", params={"fields": "summary"})
            return epic["fields"]["summary"]
        except requests.HTTPError:
            return epic_key  # fall back to key if we can't fetch it

    return NO_EPIC


def get_story_points(fields):
    """Extract story points, trying the configured field and common defaults."""
    for field_name in jira_api.settings().points_fields:
        val = fields.get(field_name)
        if val is not None:
            return str(val).replace(".", ",")
    return ""


# A sprint as Data Center gives it: "com.atlassian.greenhopper.service.sprint.Sprint@1f2e[id=3,state=ACTIVE,...]".
# The items are between the first "[" and the "]" at the end. A value ends only where a known item
# starts, so a goal or name such as "Fix login, state=later" stays one value.
SPRINT_KEYS = ("id", "rapidViewId", "state", "name", "startDate", "endDate", "completeDate", "activatedDate",
               "sequence", "goal", "autoStartStop", "synced", "incompleteIssuesDestinationId")


SPRINT_TEXT_PART = re.compile(r"(?:^|,)(" + "|".join(SPRINT_KEYS) + r")=(.*?)(?=,(?:" + "|".join(SPRINT_KEYS)
                              + r")=|$)", re.DOTALL)


def sprints_of(fields):
    """Return the sprints of a story as dicts with an id, name, state ("active", "future" or "closed"),
    startDate and endDate, or [] when it has none.

    Jira Cloud gives these dicts. Jira Data Center gives each sprint as text with the same items, in
    which an empty value is "<null>".
    """
    value = fields.get(jira_api.settings().sprint_field)
    if not isinstance(value, list):
        return []
    sprints = []
    for sprint in value:
        if isinstance(sprint, str):
            text, start = sprint.rstrip(), sprint.find("[")
            if start < 0 or not text.endswith("]"):
                continue
            parts = {key: (None if item == "<null>" else item)
                     for key, item in SPRINT_TEXT_PART.findall(text[start + 1:-1])}
            number = parts.get("id") or ""
            sprint = dict(parts, id=int(number) if number.isdigit() else 0)
        if isinstance(sprint, dict):
            sprints.append(dict(sprint, state=(sprint.get("state") or "").lower()))
    return sprints


def get_sprint(fields):
    """Return the name of the active sprint of a story, or else of its latest sprint, or ""."""
    sprints = sprints_of(fields)
    if not sprints:
        return ""
    # Jira does not keep this list in sprint order, so pick by state, then by date
    state_order = {"active": 2, "future": 1}
    latest = max(sprints, key=lambda s: (state_order.get(s.get("state"), 0),
                                         s.get("endDate") or s.get("startDate") or "", s.get("id", 0)))
    return latest.get("name", "")


def in_active_sprint(fields):
    """Return True when the story is in a sprint that is running now."""
    return any(s.get("state") == "active" for s in sprints_of(fields))


def get_assignee(fields):
    assignee = fields.get("assignee")
    if assignee:
        return assignee.get("displayName", "")
    return "Unassigned"


def get_story_points_numeric(fields):
    """Extract story points as a float, or None if not set."""
    for field_name in jira_api.settings().points_fields:
        val = fields.get(field_name)
        if val is not None:
            try:
                return float(val)
            except (ValueError, TypeError):
                continue
    return None


def get_hours_estimate(fields):
    """Return the Original estimate of a story in hours, or None when it has none."""
    seconds = fields.get("timeoriginalestimate")
    return seconds / 3600 if isinstance(seconds, (int, float)) else None


def estimate_hours(fields, velocity, estimate_source="points"):
    """Return the estimate of a story in hours, or None when it has no points and no Original estimate.

    Points count as points times velocity. When a story has both, estimate_source "points" uses the
    points and "hours" the Original estimate.
    """
    points = get_story_points_numeric(fields)
    from_points = points * velocity if points is not None else None
    hours = get_hours_estimate(fields)
    first, second = (hours, from_points) if estimate_source == "hours" else (from_points, hours)
    return first if first is not None else second


def default_hours_for(fields, config):
    """Return the hours of a story without an estimate: those of its type in default_hours_by_type, else default_hours.

    An issue without a type counts as a Story, as the velocity command names it.
    """
    issue_type = ((fields.get("issuetype") or {}).get("name") or "Story").lower()
    return config.default_hours_by_type.get(issue_type, config.default_hours)


def get_time_spent_hours(fields):
    """Return the hours logged on a story in Jira, with those of its sub-tasks, or 0."""
    seconds = fields.get("aggregatetimespent") or fields.get("timespent") or 0
    return seconds / 3600


def story_progress(fields, total_hours, config):
    """Return the progress of a story from 0 to 1, and whether it comes from its time spent.

    A story in a status of 100% is done. With progress_from_time_spent, an open story with hours
    logged is as far along as its time spent is of its total hours. When it has no hours logged,
    or as many hours as its estimate or more, its status gives the progress.
    """
    progress = config.statuses.get(fields.get("status", {}).get("name", "").lower(), 0)
    if progress >= 1.0 or not config.progress_from_time_spent or total_hours <= 0:
        return progress, False
    spent = get_time_spent_hours(fields)
    if 0 < spent < total_hours:
        return spent / total_hours, True
    return progress, False


def story_fields(start_date_field=None):
    """Return the Jira fields to fetch for a story to plan, with the Start date field when there is one."""
    fields = with_epic_link(f"summary,status,assignee,parent,{jira_api.settings().points_field_list},{jira_api.settings().sprint_field},"
                            f"duedate,created,issuetype,issuelinks,timespent,aggregatetimespent,"
                            f"timeoriginalestimate,components")
    return f"{fields},{start_date_field}" if start_date_field else fields


def fetch_stories_for_epic(epic_key, start_date_field=None, issue_types=jira_api.DEFAULT_ISSUE_TYPES, components=()):
    """Fetch all issues of the given issue types belonging to an epic, only those with one of the
    given components when there are any.

    In Jira Cloud this tries the parent first (team-managed projects), then the Epic Link
    (company-managed projects). Data Center only has the Epic Link. Returns list of issue dicts.
    """
    fields = story_fields(start_date_field)
    condition = f"{jira_api.issue_type_clause(issue_types)}{jira_api.component_clause(components)} ORDER BY key ASC"
    queries = [f'"Epic Link" = {epic_key} AND {condition}']
    if jira_api.is_cloud():
        queries.insert(0, f"parent = {epic_key} AND {condition}")

    for i, jql in enumerate(queries):
        try:
            issues = jira_api.search_issues(jql, fields)
        except requests.HTTPError as e:
            more = ", trying fallback" if i < len(queries) - 1 else ""
            print(f"Warning: JQL query for epic {epic_key} failed ({e}){more}", file=sys.stderr)
            continue
        if issues:
            return issues
        if components and jql.startswith("parent ") and jira_api.search_issues(f"parent = {epic_key}", "key", limit=1):
            # The epic has stories through its parent, just none in the components
            return []

    return []


def fetch_stories_by_keys(story_keys, warn_missing=True, start_date_field=None):
    """Fetch specific stories by their Jira keys.

    With warn_missing, print a warning for each key that Jira does not return.
    """
    issues = jira_api.search_keys(list(story_keys), story_fields(start_date_field), chunked=True)
    by_key = {issue["key"]: issue for issue in issues}

    # Warn about missing stories
    for key in story_keys if warn_missing else ():
        if key not in by_key:
            print(f"Warning: story {key} not found in Jira, skipping", file=sys.stderr)

    return by_key


def fetch_backlog_order(story_keys):
    """Return {story key: position in the Jira backlog} for the given stories, based on the Rank field."""
    issues = jira_api.search_keys(story_keys, "summary", order_by="Rank ASC")
    return {issue["key"]: position for position, issue in enumerate(issues)}


def issue_type_noun(name, count):
    """Return a Jira issue type name as a lowercase noun for the count, such as "story", "stories" or "bugs"."""
    noun = name.lower()
    if count == 1:
        return noun
    if noun.endswith("y") and noun[-2:-1] not in ("a", "e", "i", "o", "u"):
        return noun[:-1] + "ies"
    return noun + ("es" if noun.endswith(("s", "x", "ch", "sh")) else "s")


def done_day(fields):
    """Return the day a finished issue moved to a done status, or None when Jira does not say.

    That is the day its status category changed, or else the day it was resolved: Jira Data
    Center does not have the first everywhere.
    """
    text = (fields.get("statuscategorychangedate") or fields.get("resolutiondate") or "")[:10]
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def fetch_finished_stories(start, end, issue_types=jira_api.DEFAULT_ISSUE_TYPES):
    """Fetch the issues of the given issue types that moved to a done status from start up to end (not included).

    Data Center cannot search on statusCategoryChangedDate, so there the issues are those now done
    whose status changed in that time, and those not done in that time are left out by done_day.
    An issue without a resolution date was done on its last status change. One without either is left out.
    """
    if jira_api.is_cloud():
        changed = f'statusCategoryChangedDate >= "{start}" AND statusCategoryChangedDate < "{end}"'
    else:
        changed = f'status CHANGED DURING ("{start}", "{end}")'
    jql = (f'project = {jira_api.settings().project} AND {jira_api.issue_type_clause(issue_types)} AND statusCategory = Done '
           f'AND {changed} ORDER BY key ASC')
    fields = (f"summary,assignee,issuetype,statuscategorychangedate,resolutiondate,{jira_api.settings().points_field_list},"
              f"timeoriginalestimate")
    issues = jira_api.search_issues(jql, fields)
    if not jira_api.is_cloud():
        # An issue without a resolution date was done on its last status change: it is in a done status now
        undated = [issue for issue in issues if done_day(issue["fields"]) is None]
        for key, changes in fetch_all_status_changes(undated).items():
            if changes:
                fields_of = next(issue["fields"] for issue in undated if issue["key"] == key)
                fields_of["statuscategorychangedate"] = changes[-1][0].isoformat()
        # Without any date, the time the issue was done is unknown, so it is left out
        unknown = [issue["key"] for issue in issues if done_day(issue["fields"]) is None]
        if unknown:
            print(f"Warning: left out {len(unknown)} finished {'issue' if len(unknown) == 1 else 'issues'} "
                  f"without a resolution date or status history: {', '.join(unknown)}", file=sys.stderr)
        issues = [issue for issue in issues
                  if (day := done_day(issue["fields"])) is not None and start <= day < end]
    return issues


def fetch_sprint_stories(include_open, include_future, start_date_field=None, issue_types=jira_api.DEFAULT_ISSUE_TYPES,
                         components=()):
    """Fetch the project's issues of the given issue types in open sprints, future sprints or both,
    only those with one of the given components when there are any."""
    sprint_functions = []
    if include_open:
        sprint_functions.append("openSprints()")
    if include_future:
        sprint_functions.append("futureSprints()")
    sprint_clause = " OR ".join(f"sprint in {f}" for f in sprint_functions)
    jql = (f"project = {jira_api.settings().project} AND {jira_api.issue_type_clause(issue_types)} AND ({sprint_clause})"
           f"{jira_api.component_clause(components)} ORDER BY key ASC")
    return jira_api.search_issues(jql, story_fields(start_date_field))


CHANGELOG_BULK_SIZE = 1000


def history_day(created):
    """Return the day of the "created" time of a Jira change history.

    The time is text such as "2026-10-07T15:00:00.000+0200", or a number of milliseconds since
    1970, as in the bulk changelog. A number gives the day in the time zone of this computer.
    """
    if isinstance(created, (int, float)) or str(created).isdigit():
        return datetime.fromtimestamp(int(created) / 1000).date()
    return date.fromisoformat(created[:10])


def status_changes_from_histories(histories):
    """Return the status changes in a list of Jira change histories as (date, new status name), oldest first."""
    def order(history):
        # Jira numbers the histories in the order they were made, so the number orders changes on one day
        number = str(history.get("id", ""))
        return history_day(history["created"]), int(number) if number.isdigit() else 0

    changes = []
    for history in sorted(histories, key=order):
        day = history_day(history["created"])
        for item in history.get("items", []):
            if item.get("field") == "status":
                changes.append((day, item.get("toString") or ""))
    return changes


def fetch_status_changes(issue_key):
    """Return the status changes of a story as a list of (date, new status name), oldest first."""
    if not jira_api.is_cloud():
        # Data Center has no changelog call, but gives the whole changelog of an issue with expand
        data = jira_api.jira_get(f"issue/{issue_key}", params={"fields": "status", "expand": "changelog"})
        return status_changes_from_histories((data.get("changelog") or {}).get("histories", []))
    histories = []
    start_at = 0
    while True:
        data = jira_api.jira_get(f"issue/{issue_key}/changelog", params={"startAt": start_at, "maxResults": 100})
        values = data.get("values", [])
        histories.extend(values)
        start_at += len(values)
        if data.get("isLast", True) or not values:
            break
    return status_changes_from_histories(histories)


def fetch_status_changes_search(issues):
    """Return {issue key: status changes} for the given issues, from their changelog in a Jira search.

    This is for Data Center, which has no bulk changelog. An issue whose changelog the search
    cuts off is fetched by itself. This raises requests.RequestException when a call fails, and
    ValueError when Jira answers in another form.
    """
    keys = [issue["key"] for issue in issues]
    changes = {}
    for first in range(0, len(keys), CHANGELOG_BULK_SIZE):
        chunk = keys[first:first + CHANGELOG_BULK_SIZE]
        for issue in jira_api.search_issues(f"key in ({', '.join(chunk)})", "status", expand="changelog"):
            changelog = issue.get("changelog")
            if not isinstance(changelog, dict):
                raise ValueError(f"the answer has no changelog for {issue.get('key')}")
            histories = changelog.get("histories") or []
            if changelog.get("total", len(histories)) > len(histories):
                changes[issue["key"]] = fetch_status_changes(issue["key"])
            else:
                changes[issue["key"]] = status_changes_from_histories(histories)
    missing = [key for key in keys if key not in changes]
    if missing:
        raise ValueError(f"the answer has no {', '.join(missing)}")
    return changes


def fetch_status_changes_bulk(issues):
    """Return {issue key: status changes} for the given issues, from the bulk changelog of Jira.

    issues are Jira issue dicts with an "id" and a "key". The status changes are as in
    fetch_status_changes. This raises requests.RequestException when a call fails, and
    ValueError when Jira answers in another form. On Data Center the changelogs come from a search.
    """
    if not jira_api.is_cloud():
        return fetch_status_changes_search(issues)
    key_by_id = {str(issue["id"]): issue["key"] for issue in issues}
    histories = {key: [] for key in key_by_id.values()}
    ids = list(key_by_id)
    for first in range(0, len(ids), CHANGELOG_BULK_SIZE):
        body = {"issueIdsOrKeys": ids[first:first + CHANGELOG_BULK_SIZE], "fieldIds": ["status"],
                "maxResults": 10000}
        while True:
            data = jira_api.jira_post("changelog/bulkfetch", body)
            if not isinstance(data.get("issueChangeLogs"), list):
                raise ValueError("the answer has no issueChangeLogs")
            for log in data["issueChangeLogs"]:
                key = key_by_id.get(str(log.get("issueId")))
                if key is None:
                    raise ValueError(f"the answer has an unknown issue {log.get('issueId')!r}")
                histories[key].extend(log.get("changeHistories") or [])
            if not data.get("nextPageToken"):
                break
            body = dict(body, nextPageToken=data["nextPageToken"])
    return {key: status_changes_from_histories(found) for key, found in histories.items()}


def fetch_all_status_changes(issues):
    """Return {issue key: status changes} for the given Jira issue dicts, which have an "id" and a "key".

    The status changes are as in fetch_status_changes. This uses the bulk changelog of Jira,
    one call per 1000 issues. When that fails, it fetches the changelog of each issue,
    PARALLEL_CALLS at a time.
    """
    if not issues:
        return {}
    try:
        return fetch_status_changes_bulk(issues)
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        print(f"Warning: the bulk changelog of Jira failed ({e}), so the history of each story is fetched "
              f"separately, {jira_api.PARALLEL_CALLS} at a time", file=sys.stderr)
    keys = [issue["key"] for issue in issues]
    with ThreadPoolExecutor(max_workers=jira_api.PARALLEL_CALLS) as pool:
        return dict(zip(keys, pool.map(fetch_status_changes, keys)))


def work_dates(status_changes, statuses, work_start_progress=0.0):
    """Return (first day of work, day it was done) from a story's status changes, or None.

    The first day of work is the first change to a status with progress above 0 and at least
    work_start_progress. The day it was done is the last change to a status with progress 100.
    The result is None if there is no such change.
    """
    start = end = None
    for day, status in status_changes:
        progress = statuses.get(status.lower(), 0)
        if progress > 0 and progress >= work_start_progress and start is None:
            start = day
        if progress >= 1.0:
            end = day
    if end is None:
        return None
    if start is None or start > end:
        start = end
    return start, end


def implementation_stretches(status_changes, status, statuses):
    """Return the stretches a story spent in the given status (any case) or a later one.

    The result is a list of (first day, day it moved back) pairs, oldest first. The day it
    moved back is None for a stretch that is still going on. A later status is one with more
    progress in statuses that is not done. So a story that goes back from Code Review for
    rework stays in its stretch, but the days a story was parked, for example back in Ready
    for Development, are left out. Before the first change the story counts as in an earlier status.
    """
    progress = statuses.get(status.lower(), 0)
    stretches = []
    start = None
    for day, name in status_changes:
        in_work = progress <= statuses.get(name.lower(), 0) < 1.0
        if in_work and start is None:
            start = day
        elif not in_work and start is not None:
            if day > start:  # a move back on the same day leaves no stretch
                stretches.append((start, day))
            start = None
    if start is not None:
        stretches.append((start, None))
    return stretches


def link_dependencies(issues, link_types):
    """Return {story key: {key of a story it waits for, ...}} from the Jira links between the given issues.

    Only links of the given lowercase type names count. They must work like Blocks: an issue
    that "blocks" another must finish before the other, which "is blocked by" it, can start.
    Links to issues that are not in the given list are left out.
    """
    keys = {issue["key"] for issue in issues}
    dependencies = {}
    for issue in issues:
        for link in issue["fields"].get("issuelinks") or []:
            if (link.get("type") or {}).get("name", "").lower() not in link_types:
                continue
            # Jira describes a link from this issue: it "blocks" an outwardIssue
            # and "is blocked by" an inwardIssue
            if "outwardIssue" in link:
                waiting, first = link["outwardIssue"]["key"], issue["key"]
            elif "inwardIssue" in link:
                waiting, first = issue["key"], link["inwardIssue"]["key"]
            else:
                continue
            if waiting in keys and first in keys:
                dependencies.setdefault(waiting, set()).add(first)
    return dependencies


def fetch_jira_fields():
    """Return the list of all Jira fields, or [] with a warning if Jira does not give it."""
    try:
        return jira_api.jira_get("field")
    except requests.RequestException as e:
        print(f"Warning: could not read the list of Jira fields ({e}), so stories and epics get no start date, "
              f"badge fields are not checked and badge tooltips show field IDs", file=sys.stderr)
        return []


def find_start_date_field(jira_fields):
    """Return the id of the Jira field named "Start date", or None if there is none."""
    for field in jira_fields:
        if field.get("name", "").lower() == "start date" and (field.get("schema") or {}).get("type") == "date":
            return field["id"]
    return None


def field_values(value):
    """Return the value of a Jira field as a list of (text, parent), or [] when the field is empty.

    This handles text, numbers, checkboxes and select lists (options with a "value"),
    cascading selects (an option with a "child" option, as "Parent > Child"),
    users (with a "displayName"), other objects with a "name", and rich text (an ADF document).
    parent is the parent option of a cascading select, and None for any other value.
    """
    if value is None or value is False or value == "":
        return []
    if isinstance(value, list):
        return [item_value for item in value for item_value in field_values(item)]
    if isinstance(value, dict) and value.get("type") == "doc":
        text = " ".join(adf_text(value).split())
        return [(text, None)] if text else []
    if isinstance(value, dict):
        for key in ("value", "displayName", "name"):
            # An option with the value 0 is that value, the same as a number field holding 0
            own = field_values(value.get(key)) if not isinstance(value.get(key), (dict, list)) else []
            if own:
                child = field_values(value.get("child"))
                parent = own[0][0]
                return [(f"{parent} > {child[0][0]}", parent) if child else (parent, None)]
        return []
    if value is True:
        return [("Yes", None)]
    if isinstance(value, float) and value.is_integer():
        return [(str(int(value)), None)]  # Jira gives numbers as floats; show 5, not 5.0
    return [(str(value), None)]


def adf_text(node):
    """Return the text in a rich text (ADF) node of Jira, with a space between its blocks.

    The text nodes inside a block are joined without a space: ADF splits a word such as
    "Pre" + bold "mium" into two text nodes wherever the formatting changes.
    Mentions, emoji, statuses, dates and links keep their text in their attrs.
    """
    kind, attrs = node.get("type"), node.get("attrs") or {}
    if kind == "text":
        return node.get("text", "")
    if kind == "hardBreak":
        return " "
    if kind in ("mention", "emoji", "status"):
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind == "date":
        try:
            # The timestamp is midnight UTC of the date
            return datetime.fromtimestamp(int(attrs.get("timestamp")) / 1000, timezone.utc).date().isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            return ""
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return f" {attrs.get('url', '')} "
    inner = "".join(adf_text(child) for child in node.get("content", []) if isinstance(child, dict))
    # A block such as a paragraph, heading or list item has content; a space keeps it apart from the next
    return f" {inner} " if "content" in node else inner


BADGE_TEXT_LENGTH = 30


def epic_badges(fields, badges, field_names):
    """Return the badges for an epic with these Jira fields, as [{text, title, search, color, stripe}, ...].

    search is the label and the field values in full, for the search box.

    An epic gets a badge when the field of that badge has a value: one of the 'values' of the badge,
    or without 'values' any value but "No", "False" or 0. A value "Parent > Child" of a cascading
    select also matches on its parent alone. The badge shows its label, or those values of the field
    when it has no label, cut off at BADGE_TEXT_LENGTH. The label is never cut off, because the
    tooltip does not show it.
    """
    def matches(value, texts):
        text, parent = value
        return text.lower() in texts or (parent is not None and parent.lower() in texts)

    result = []
    for badge in badges:
        values = field_values(fields.get(badge["field"]))
        if badge["values"]:
            values = [v for v in values if matches(v, badge["values"])]
        else:
            values = [v for v in values if not matches(v, gantt_config.NO_BADGE_VALUES)]
        values = [text for text, _ in values]
        if not values:
            continue
        name = field_names.get(badge["field"], badge["field"])
        text = ", ".join(values)
        if len(text) > BADGE_TEXT_LENGTH:
            text = text[:BADGE_TEXT_LENGTH - 1].rstrip() + "…"
        text = badge["label"] or text
        result.append({
            "text": text,
            "title": f"{name}: {', '.join(values)}",
            "search": f"{badge['label']} {', '.join(values)}".strip(),
            "color": badge["color"],
            "stripe": badge["stripe"],
        })
    return result


def fetch_epics(epic_keys, start_date_field=None, badges=(), field_names=None):
    """Return {epic key: {key, name, space, start, due, badges, status, original_estimate}} for the given epics.

    space is the name of the Jira space (project) of the epic, and space_avatar the address of its
    avatar image, or "".

    start and due are YYYY-MM-DD strings, or "" when the epic has no such date in Jira.
    badges is the list from epic_badges for the [[badges]] of the configuration.
    status is the name of the Jira status, or "". original_estimate is the Original estimate in hours,
    or None when the epic has none.
    """
    fields = ",".join(["summary", "duedate", "project", "status", "timeoriginalestimate", "components"] + ([start_date_field] if start_date_field else [])
                      + [badge["field"] for badge in badges])
    epics = {}
    for issue in jira_api.search_keys(epic_keys, fields):
        f = issue["fields"]
        epics[issue["key"]] = epic_record(
            issue["key"], f.get("summary") or issue["key"],
            space=(f.get("project") or {}).get("name", ""),
            space_avatar=((f.get("project") or {}).get("avatarUrls") or {}).get("24x24", ""),
            start=(f.get(start_date_field) or "")[:10] if start_date_field else "",
            due=(f.get("duedate") or "")[:10],
            status=(f.get("status") or {}).get("name", ""),
            components=[c.get("name", "") for c in f.get("components") or []],
            original_estimate=(f["timeoriginalestimate"] / 3600
                               if f.get("timeoriginalestimate") is not None else None),
            badges=epic_badges(f, badges, field_names or {}))
    return epics


def epic_record(key, name, *, space="", space_avatar="", start="", due="", status="", components=(),
                original_estimate=None, badges=()):
    """Return an epic as fetch_epics gives it, so the demo builds the same shape."""
    return {"key": key, "name": name, "space": space, "space_avatar": space_avatar, "start": start,
            "due": due, "badges": list(badges), "status": status, "components": list(components),
            "original_estimate": original_estimate}


def find_epic_icon_url(issues):
    """Return the address of the Epic issue type icon, or "" if Jira has none."""
    # In team-managed projects the parent of a story is its epic, with its issue type
    for issue in issues:
        parent_type = ((issue["fields"].get("parent") or {}).get("fields") or {}).get("issuetype") or {}
        if parent_type.get("name", "").lower() == "epic" and parent_type.get("iconUrl"):
            return parent_type["iconUrl"]
    try:
        issue_types = jira_api.jira_get("issuetype")
    except requests.RequestException:
        return ""
    for issue_type in issue_types:
        if issue_type.get("name", "").lower() == "epic" and issue_type.get("iconUrl"):
            return issue_type["iconUrl"]
    return ""


ICON_TYPE = re.compile(r"image/[a-z0-9.+-]+")


ICON_MAX_BYTES = 256 * 1024  # the largest icon that is downloaded; an issue type icon is a few kB


def same_site(a, b):
    """Return True if two https addresses have the same host and port."""
    a, b = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    try:
        return (a.scheme == b.scheme == "https" and bool(a.hostname)
                and a.hostname.lower() == (b.hostname or "").lower() and (a.port or 443) == (b.port or 443))
    except ValueError:  # a port that is not a number
        return False


def fetch_icon_images(urls):
    """Download icon images from Jira and return {address: data URI}.

    Only https addresses are downloaded, of at most ICON_MAX_BYTES. The Jira login goes only to the host
    and port of JIRA_URL and of the API address. An icon that cannot be downloaded is left out, with a warning.
    """
    def download(url):
        if urllib.parse.urlsplit(url).scheme != "https":
            print(f"Warning: icon {url} is not an https address, so it is not downloaded", file=sys.stderr)
            return None
        # An icon on the site address is fetched through the gateway too, when there is one
        if url.startswith(jira_api.settings().url + "/"):
            url = jira_api.jira_api_url() + url[len(jira_api.settings().url):]
        # The login goes only to Jira itself: an icon address from Jira can name any other site
        on_jira = same_site(url, jira_api.settings().url) or same_site(url, jira_api.jira_api_url())
        try:
            # No redirects, so the login cannot follow one to another site
            with requests.get(url, timeout=30, stream=True, allow_redirects=False,
                              **(jira_api.jira_auth() if on_jira else {})) as resp:
                resp.raise_for_status()
                if resp.is_redirect:
                    raise requests.RequestException(f"redirects to {resp.headers.get('Location', '')}")
                content = b""
                for chunk in resp.iter_content(64 * 1024):
                    content += chunk
                    if len(content) > ICON_MAX_BYTES:
                        raise requests.RequestException(f"larger than {ICON_MAX_BYTES // 1024} kB")
        except requests.RequestException as e:
            print(f"Warning: could not download icon {url}: {e}", file=sys.stderr)
            return None
        content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        # Only a plain image type: the type goes into the page, so a quote in it could run script
        if not ICON_TYPE.fullmatch(content_type):
            print(f"Warning: icon {url} is not an image ({content_type or 'no type'})", file=sys.stderr)
            return None
        return f"data:{content_type};base64,{base64.b64encode(content).decode('ascii')}"

    urls = sorted(set(urls))
    with ThreadPoolExecutor(max_workers=jira_api.PARALLEL_CALLS) as pool:
        return {url: image for url, image in zip(urls, pool.map(download, urls)) if image}


def resolve_epic_for_issue(issue, epic_cache):
    """Resolve epic name for an issue, using and updating the cache."""
    cache_key = epic_key_of(issue["fields"])

    if cache_key and cache_key in epic_cache:
        return epic_cache[cache_key]

    epic_name = resolve_epic_name(issue)
    if cache_key:
        epic_cache[cache_key] = epic_name
    return epic_name


def fetch_epic_worklog_hours(epic_keys):
    """Return {epic key: {Monday: hours}} of all the worklogs on the given epics.

    The hours of a worklog count in the week, as its Monday, of the day it started. All worklogs
    count, whoever logged them. The epics are fetched PARALLEL_CALLS at a time. When a request
    fails, this prints a warning and gives None for that epic, which then has no budget chart.
    """
    def fetch(epic_key):
        hours = {}
        try:
            for worklog in jira_api.iter_worklogs(epic_key):
                day = date.fromisoformat(worklog["started"][:10])
                monday = day - timedelta(days=day.weekday())
                hours[monday] = hours.get(monday, 0.0) + worklog.get("timeSpentSeconds", 0) / 3600
            return hours
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            print(f"Warning: could not read the worklogs of epic {epic_key} ({e}), so it has no budget chart",
                  file=sys.stderr)
            return None

    with ThreadPoolExecutor(max_workers=jira_api.PARALLEL_CALLS) as pool:
        return dict(zip(epic_keys, pool.map(fetch, epic_keys)))


TEAM_LOOKBACK_DAYS = 90


def fetch_recent_assignees(days=TEAM_LOOKBACK_DAYS):
    """Return the display names of the active people assigned to issues of the project updated in the last days."""
    jql = f"project = {jira_api.settings().project} AND assignee is not EMPTY AND updated >= -{days}d ORDER BY key ASC"
    names = set()
    for issue in jira_api.search_issues(jql, "assignee"):
        assignee = issue["fields"].get("assignee") or {}
        # App accounts, such as automation bots, are not team members
        if (assignee.get("displayName") and assignee.get("active", True)
                and assignee.get("accountType", "atlassian") == "atlassian"):
            names.add(assignee["displayName"])
    return sorted(names, key=str.lower)


def fetch_project_statuses(issue_types=jira_api.DEFAULT_ISSUE_TYPES):
    """Return the (name, category) of the statuses of the given issue types in the project.

    The category is the key of the Jira status category: "new", "indeterminate" or "done". The statuses
    are sorted by category in that order. Without such issue types, the statuses of all types are returned.
    """
    per_type = jira_api.jira_get(f"project/{jira_api.settings().project}/statuses")
    wanted = {name.lower() for name in issue_types}
    types = [t for t in per_type if t.get("name", "").lower() in wanted] or per_type
    statuses = {}
    for issue_type in types:
        for status in issue_type.get("statuses", []):
            statuses.setdefault(status["name"], (status.get("statusCategory") or {}).get("key", ""))
    order = ["new", "indeterminate", "done"]
    return sorted(statuses.items(), key=lambda item: order.index(item[1]) if item[1] in order else 1)


def fetch_open_epics():
    """Return the (key, summary) of the epics of the project that are not done, in Jira rank order."""
    jql = f"project = {jira_api.settings().project} AND issuetype = Epic AND statusCategory != Done ORDER BY Rank ASC"
    return [(issue["key"], issue["fields"].get("summary") or "") for issue in jira_api.search_issues(jql, "summary")]


def check_components(components, keys=()):
    """Return the components with the names Jira gives them, or stop with an error for one that no project
    of the plan has.

    The projects are JIRA_PROJECT and those of the given issue keys, such as the epics and stories of the
    configuration. Jira refuses a search on a component that does not exist, which would leave the chart
    empty. When a list of components cannot be read, the names are used as they are.
    """
    projects = sorted({jira_api.settings().project} | {key.rsplit("-", 1)[0] for key in keys if "-" in key})
    known = {}
    for project in projects:
        try:
            known.update({c["name"].lower(): c["name"] for c in jira_api.jira_get(f"project/{project}/components")})
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            print(f"Warning: could not read the components of {project} ({e}), so they are not checked",
                  file=sys.stderr)
            return components
    unknown = [name for name in components if name.lower() not in known]
    if unknown:
        print(f"Error: {', '.join(projects)} {'has' if len(projects) == 1 else 'have'} no component "
              f"{', '.join(repr(n) for n in unknown)}. The components are: "
              f"{', '.join(sorted(known.values(), key=str.lower)) or 'none'}", file=sys.stderr)
        sys.exit(1)
    return tuple(known[name.lower()] for name in components)
