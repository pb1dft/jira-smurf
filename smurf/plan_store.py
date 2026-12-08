"""Plan snapshots for the history and the comparison, and the series of the budget charts."""

import glob
import json
import os
import sys
from datetime import date, timedelta

from . import issue_data


def plan_snapshot(scheduled, status_map, run_date):
    """Return the plan of one run as a dict that can be stored as JSON.

    Story "end" is the moment the work is done, as in the scheduled stories. Plans from before
    moments were used have dates only, which are at 00:00, so their end is the day after the last day.
    """
    stories = []
    for s in scheduled:
        progress = s.get("progress", status_map.get(s["status"].lower(), 0))
        stories.append({
            "key": s["key"],
            "title": s["title"],
            "epic": s["epic"],
            "epic_key": s.get("epic_key", ""),
            "issue_type": s.get("issue_type", ""),
            "issue_type_icon_url": s.get("issue_type_icon_url", ""),
            "assignee": s.get("assignee"),
            "status": s["status"],
            "progress": progress,
            "total_hours": s["total_hours"],
            "remaining_hours": s["effort"],
            "start": s["start"],
            "end": s["end"],
        })
    return {"date": run_date.isoformat(), "stories": stories}


def load_snapshots(history_dir):
    """Return all plan-YYYY-MM-DD.json snapshots in history_dir, oldest first."""
    snapshots = []
    for path in sorted(glob.glob(os.path.join(history_dir, "plan-*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                snapshot = json.load(f)
            date.fromisoformat(snapshot["date"])
        except (OSError, ValueError, KeyError) as e:
            print(f"Warning: skipping snapshot {path}: {e}", file=sys.stderr)
            continue
        snapshots.append(snapshot)
    snapshots.sort(key=lambda s: s["date"])
    return snapshots


def pick_baseline(snapshots, run_date, since=None):
    """Return the snapshot to compare with, or None. A snapshot of run_date is never used.

    Without since, this is the latest snapshot. With since, it is the latest snapshot on or
    before that date, or the oldest snapshot if there is none before it.
    """
    earlier = [s for s in snapshots if s["date"] < run_date.isoformat()]
    if not earlier:
        return None
    if since is None:
        return earlier[-1]
    on_or_before = [s for s in earlier if s["date"] <= since.isoformat()]
    baseline = on_or_before[-1] if on_or_before else earlier[0]
    if baseline["date"] != since.isoformat():
        print(f"Warning: there is no earlier snapshot of {since} to compare with, "
              f"using the one of {baseline['date']}", file=sys.stderr)
    return baseline


def budget_series(epic, stories, done_days, worklog_hours, velocity, today, estimate_source="points"):
    """Return the weekly Spent and EAC of an epic, for its budget chart.

    epic is an entry of fetch_epics and stories are the Jira issues of the epic. done_days is
    {story key: day it became done}, with the day of creation for a done story without a day.
    worklog_hours is {Monday: hours} from fetch_epic_worklog_hours, and velocity the hours per story point.
    The weeks run by Monday from the first week with booked hours up to the week of today, so an epic
    without booked hours has no weeks and no chart. spent is the
    cumulative worklog hours. The ETC of a week is the estimate in hours of the stories that exist and
    are not done at the end of that week, from estimate_hours, and eac is spent plus ETC, or None before
    the first week with an estimated story. unestimated lists the open stories without an estimate, which
    count as 0.
    """
    def monday(day):
        return day - timedelta(days=day.weekday())

    created = {story["key"]: date.fromisoformat(story["fields"]["created"][:10]) for story in stories}
    estimates = {story["key"]: issue_data.estimate_hours(story["fields"], velocity, estimate_source) for story in stories}
    unestimated = [key for key in created if estimates[key] is None and key not in done_days]
    result = {"key": epic["key"], "name": epic["name"], "status": epic["status"],
              "baseline": epic["original_estimate"], "weeks": [], "spent": [], "eac": [],
              "unestimated": unestimated}
    booked = [week for week, hours in worklog_hours.items() if hours > 0]
    if not booked:
        return result
    weeks = []
    week = min(booked)
    while week <= monday(today):
        weeks.append(week)
        week += timedelta(days=7)

    done = done_days
    first_estimate = min((created[key] for key in estimates if estimates[key] is not None), default=None)
    spent = 0.0
    for week in weeks:
        end = week + timedelta(days=6)
        spent += worklog_hours.get(week, 0.0)
        etc = sum(estimates[key] or 0 for key in created
                  if created[key] <= end and not (key in done and done[key] <= end))
        result["weeks"].append(week)
        result["spent"].append(spent)
        result["eac"].append(spent + etc if first_estimate is not None and end >= first_estimate else None)
    return result


def budget_series_list(epics_info, stories_by_epic, done_days, worklog_hours, velocity, today,
                       estimate_source="points"):
    """Return the budget_series of each epic of stories_by_epic, {epic key: [stories]}, in that order.

    worklog_hours is the result of fetch_epic_worklog_hours. An epic whose worklogs could not be read
    (None) is left out, so it has no budget chart.
    """
    return [budget_series(epics_info[key], stories, done_days, worklog_hours[key], velocity, today, estimate_source)
            for key, stories in stories_by_epic.items() if worklog_hours.get(key) is not None]


def nice_ceiling(value):
    """Return the smallest number of 1, 2 or 5 times a power of ten that is at least value (at least 1)."""
    power = 1
    while power * 10 < value:
        power *= 10
    return next(factor * power for factor in (1, 2, 5, 10) if factor * power >= value)


def plan_history(snapshots, today):
    """Return the snapshots before today, newest first, for the plan comparison in the chart.

    Each is {"date", "stories": {key: [start, end, progress, total hours, remaining hours, status, assignee]}},
    with end the moment the work is done. The assignee is None in plans from before it was stored.
    """
    plans = []
    for snap in snapshots:
        if snap["date"] >= today.isoformat():
            continue
        plans.append({
            "date": snap["date"],
            "stories": {s["key"]: [s["start"], s["end"], s["progress"], s.get("total_hours"),
                                   s["remaining_hours"], s["status"], s.get("assignee")]
                        for s in snap["stories"]},
        })
    plans.sort(key=lambda plan: plan["date"], reverse=True)
    return plans


def earlier_story_keys(snapshots, current_keys, today):
    """Return the keys of the stories in snapshots before today that are not in current_keys, each once."""
    keys = {}
    for snap in snapshots:
        if snap["date"] >= today.isoformat():
            continue
        for s in snap["stories"]:
            if s["key"] not in current_keys:
                keys[s["key"]] = True
    return list(keys)


def removed_stories(snapshots, current_keys, today):
    """Return the stories that are open in a snapshot before today and not in current_keys.

    Each story is given once, as in the newest snapshot that has it.
    """
    removed = {}
    for snap in sorted(snapshots, key=lambda snap: snap["date"], reverse=True):
        if snap["date"] >= today.isoformat():
            continue
        for s in snap["stories"]:
            if s["key"] not in current_keys and s["key"] not in removed and s["progress"] < 1.0:
                removed[s["key"]] = s
    return list(removed.values())
