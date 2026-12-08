"""The planner: working days and hours of the team, and the schedule of the stories."""

import heapq
import sys
from datetime import date, datetime, time, timedelta

from . import clock, issue_data


DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


DEFAULT_WORKDAYS = ("mon", "tue", "wed", "thu", "fri")


def is_in_team(d, availability):
    """Return True if date d is in one of the in_team periods of this member, or if there are none."""
    periods = availability.get("in_team")
    if periods is None:
        return True
    return any((first is None or first <= d) and (last is None or d <= last) for first, last in periods)


def last_team_day(availability):
    """Return the last day of the last in_team period of this member, or None if there is no last day."""
    periods = availability.get("in_team")
    if not periods or any(last is None for _, last in periods):
        return None
    return max(last for _, last in periods)


def hours_on(d, availability):
    """Return the hours this member works on date d. A day off, or a day outside the team, has 0 hours."""
    if d in availability.get("days_off", ()) or not is_in_team(d, availability):
        return 0
    return availability.get(DAY_KEYS[d.weekday()], 0)


def hours_worked(start, end, availability):
    """Return the hours this member works from start up to end (not included)."""
    hours = 0
    d = start
    while d < end:
        hours += hours_on(d, availability)
        d += timedelta(days=1)
    return hours


def next_working_day(d, availability):
    """Return the first day from d on where this member has hours > 0, or None if there is no such day."""
    last = last_team_day(availability)
    while last is None or d <= last:
        if hours_on(d, availability) > 0:
            return d
        d += timedelta(days=1)
    return None


def has_working_hours(availability):
    """Return True if the member has hours on at least one weekday."""
    return sum(availability.get(d, 0) for d in ("mon", "tue", "wed", "thu", "fri")) > 0


def day_start(d):
    """Return the moment date d starts, at 00:00."""
    return datetime.combine(d, time())


def format_moment(moment):
    """Return a moment as YYYY-MM-DD at 00:00, and as YYYY-MM-DD HH:MM at any other minute."""
    moment = day_start(moment.date()) + timedelta(minutes=round((moment - day_start(moment.date())).seconds / 60))
    return moment.strftime("%Y-%m-%d" if moment.time() == time() else "%Y-%m-%d %H:%M")


def parse_moment(text):
    """Return the moment of a YYYY-MM-DD or YYYY-MM-DD HH:MM text. A date without a time is at 00:00."""
    return datetime.fromisoformat(text)


def last_day(end):
    """Return the last day of a bar from its end, the moment after its work (YYYY-MM-DD [HH:MM])."""
    return (parse_moment(end) - timedelta(minutes=1)).date()


def next_working_moment(moment, availability):
    """Return the first moment from moment on where this member works, or None if there is no such moment."""
    if moment.time() != time() and hours_on(moment.date(), availability) > 0:
        return moment
    day = next_working_day(moment.date() + timedelta(days=0 if moment.time() == time() else 1), availability)
    return day_start(day) if day else None


def plan_work(first_moment, availability, hours):
    """Plans hours of work for one person from first_moment on, spreading each day's hours over that whole day.

    Returns (start, end, hours left), or None without a working day; hours are left when the person leaves first.
    """
    start = next_working_moment(first_moment, availability)
    if start is None:
        return None
    moment = start
    remaining = hours
    while True:
        day = moment.date()
        day_hours = hours_on(day, availability)
        left_today = day_hours * (1 - (moment - day_start(day)) / timedelta(days=1))
        if remaining <= left_today:
            return start, moment + timedelta(days=remaining / day_hours), 0
        remaining -= left_today
        next_moment = next_working_moment(day_start(day + timedelta(days=1)), availability)
        if next_moment is None:
            return start, day_start(day + timedelta(days=1)), remaining
        moment = next_moment


def pick_member(member_states, team, earliest, hours):
    """Return (name, plan) of the auto-assign member who finishes the work first.

    member_states has the first free moment of each member. A member who can finish the work wins
    over a member who leaves the team before it is done. If nobody can finish it, the member with
    the fewest hours left wins.
    """
    plans = {}
    for name, free_from in member_states.items():
        if team[name].get("auto_assign", True):
            plan = plan_work(max(free_from, earliest), team[name], hours)
            if plan is not None:
                plans[name] = plan
    if not plans:
        print("Error: no team member with auto_assign has working days left in the plan", file=sys.stderr)
        sys.exit(1)
    name = min(plans, key=lambda n: (plans[n][2], plans[n][1], plans[n][0]))
    return name, plans[name]


def topological_sort(keys, dependencies):
    """Sort keys so dependencies come before dependents.

    Uses Kahn's algorithm with original index as tiebreaker
    to preserve the input order where possible.
    Keys involved in circular deps are appended at the end.
    """
    key_set = set(keys)
    in_degree = {k: 0 for k in keys}
    dependents = {k: [] for k in keys}

    for key in keys:
        for dep in dependencies.get(key, []):
            if dep in key_set:
                in_degree[key] += 1
                dependents[dep].append(key)

    key_index = {k: i for i, k in enumerate(keys)}
    queue = [(key_index[k], k) for k in keys if in_degree[k] == 0]
    heapq.heapify(queue)

    result = []
    while queue:
        _, key = heapq.heappop(queue)
        result.append(key)
        for dep in dependents[key]:
            in_degree[dep] -= 1
            if in_degree[dep] == 0:
                heapq.heappush(queue, (key_index[dep], dep))

    # Append any remaining keys (circular dependencies)
    remaining = [k for k in keys if k not in set(result)]
    if remaining:
        print(f"Warning: circular dependencies detected among {remaining}", file=sys.stderr)
        result.extend(remaining)

    return result


def schedule_stories(config, story_data, ordered_keys, done_dates=None, now=None):
    """Schedule stories onto team members based on availability.

    ordered_keys is the merged, deduplicated list of story keys (epics first, then individual).
    done_dates is {story_key: (first day, last day)} for done stories with known dates. Those
    stories are placed on these days. Other done stories are placed at the start of the plan.
    Open work starts at now at the earliest, the current time by default.
    Returns list of dicts with keys:
        key, title, epic, assignee, status, start, end
    Start and end are moments as YYYY-MM-DD [HH:MM]; end is the moment the work is done.
    """
    done_dates = done_dates or {}

    # Plan the stories in groups, keeping the given order within a group:
    # done (so they don't inflate epic end dates), started, in the active sprint, the rest.
    # Started means at least the progress of work_starts_at in [statuses], or above 0 without it.
    # With progress_from_time_spent, a story with hours logged has started too.
    def _group(key):
        if key not in story_data:
            return 3
        fields = story_data[key]["fields"]
        progress = config.statuses.get(fields.get("status", {}).get("name", "").lower(), 0)
        if progress >= 1.0:
            return 0
        started = (progress >= config.work_start_progress) if config.work_start_progress > 0 else (progress > 0)
        if started or (config.progress_from_time_spent and issue_data.get_time_spent_hours(fields) > 0):
            return 1
        if issue_data.in_active_sprint(fields):
            return 2
        return 3

    ordered_keys = sorted(ordered_keys, key=_group)
    # Then make sure dependencies are always scheduled before dependents
    ordered_keys = topological_sort(ordered_keys, config.dependencies)

    # Without auto-assign, stories without an assignee are planned one after another
    # under "Unassigned", on a standard week
    standard_week = dict({day: 8 for day in config.workdays}, days_off=config.holidays)
    team = dict(config.team)
    if not config.auto_assign:
        team["Unassigned"] = standard_week

    # A story assigned in Jira to someone outside [team] stays with that person, who gets
    # their own row on a standard week and is never given other stories
    outsiders = sorted({issue_data.get_assignee(story_data[key]["fields"]) for key in ordered_keys if key in story_data}
                       - set(team) - {"Unassigned"})
    for name in outsiders:
        print(f"Note: {name} is not in [team], planning their stories on a standard week", file=sys.stderr)
        team[name] = dict(standard_week, auto_assign=False)

    member_states = {}  # {name: first moment the member is free}, only for members with working days left
    for name in team:
        if has_working_hours(team[name]):
            first_moment = next_working_moment(day_start(config.start_date), team[name])
            if first_moment is not None:
                member_states[name] = first_moment

    scheduled = []
    story_end_dates = {}  # {story_key: the moment it is done} for dependency resolution
    last_story = {}  # {member: key of the last open story planned on the member}
    done_keys = set()  # the stories that are done, which never set the start of another story
    now = now or clock.current_time()

    for story_key in ordered_keys:
        if story_key not in story_data:
            continue

        issue = story_data[story_key]
        title = issue["fields"]["summary"]
        status = issue["fields"].get("status", {}).get("name", "")
        assignee_name = issue_data.get_assignee(issue["fields"])
        sprint = issue_data.get_sprint(issue["fields"])

        sp = issue_data.get_story_points_numeric(issue["fields"])
        estimate = issue_data.estimate_hours(issue["fields"], config.velocity, config.estimate_source)
        total_hours = estimate if estimate is not None else issue_data.default_hours_for(issue["fields"], config)
        progress, from_time_spent = issue_data.story_progress(issue["fields"], total_hours, config)

        # Scale down remaining hours by progress (done stories keep full estimate)
        hours = total_hours if progress >= 1.0 else total_hours * (1.0 - progress)

        # A story that started in the implementation status has already used part of its estimate.
        # It has what is left of the estimate after the hours worked in that status or a later one,
        # or what its status says is left if that is less. Over the estimate, only its status says
        # what is left. The days it was parked in an earlier status don't count as worked.
        # The hours worked are counted on the week of the Jira assignee, or a standard week.
        # Hours logged in Jira replace this count, so it is skipped when the progress comes from them.
        if progress < 1.0 and issue.get("_implementation_date"):
            worked_week = team.get(assignee_name, standard_week)
            stretches = issue.get("_implementation_stretches", [])
            worked = sum(hours_worked(date.fromisoformat(start), date.fromisoformat(end) if end else now.date(),
                                      worked_week)
                         for start, end in stretches)
            if any(not end for _, end in stretches):
                # A story still in the implementation status has also used the part of today before now
                worked += hours_on(now.date(), worked_week) * ((now - day_start(now.date())) / timedelta(days=1))
            if total_hours - worked > 0 and not from_time_spent:
                hours = min(hours, total_hours - worked)

        member = None
        auto_assigned = False
        reasons = []  # what set the start of an open story: member, dependency, start_date, plan_start, available
        if progress >= 1.0 and story_key in done_dates:
            # A done story is shown on the days it was worked on, from its Jira status history
            first_day, done_day = done_dates[story_key]
            start_date, end_date = day_start(first_day), day_start(done_day + timedelta(days=1))
        else:
            # The story starts after its dependencies are finished, and an open story not in the past
            earliest = day_start(config.start_date)
            start_limit = None  # the day of the Start date, when it was applied
            for dep_key in config.dependencies.get(story_key, []):
                if dep_key in story_end_dates:
                    earliest = max(earliest, story_end_dates[dep_key])
                elif dep_key not in story_data:
                    print(f"Warning: dependency {dep_key} for {story_key} not in scheduled set, ignoring", file=sys.stderr)
            if progress < 1.0:
                earliest = max(earliest, now)
                # Work that has not started yet waits for the Start date of the story in Jira,
                # or else that of its epic
                if issue.get("_start_date") and _group(story_key) > 1:
                    try:
                        start_limit = day_start(date.fromisoformat(issue["_start_date"]))
                        earliest = max(earliest, start_limit)
                    except ValueError:
                        print(f"Warning: start date '{issue['_start_date']}' of {story_key} is not a date, "
                              f"ignoring it", file=sys.stderr)

            if progress >= 1.0:
                # A done story keeps its assignee from Jira and takes no time from anyone.
                # Without Jira dates, it is placed on standard working days from the plan start.
                plan = plan_work(earliest, standard_week, hours)
            else:
                # A story assigned in Jira stays with its assignee, also one outside [team].
                # Other stories go to the auto-assign member who finishes them first, or to
                # "Unassigned" when auto_assign is false.
                plan = None
                if assignee_name in member_states:
                    member = assignee_name
                    plan = plan_work(max(member_states[member], earliest), team[member], hours)
                    if plan is None:
                        member = None
                if member is None:
                    action = "auto-assigning" if config.auto_assign else "planning under 'Unassigned'"
                    if assignee_name != "Unassigned":
                        print(f"Warning: assignee '{assignee_name}' for {story_key} has no working hours left "
                              f"in the plan, {action}", file=sys.stderr)
                    if config.auto_assign:
                        member, plan = pick_member(member_states, team, earliest, hours)
                        auto_assigned = True
                    else:
                        member = "Unassigned"
                        plan = plan_work(max(member_states[member], earliest), team[member], hours)
                if plan[2] > 0:
                    print(f"Warning: {story_key} does not fit before '{member}' leaves the team on "
                          f"{last_day(format_moment(plan[1]))}, so its bar ends there", file=sys.stderr)
            start_date, end_date, _ = plan

            if progress < 1.0:
                # A constraint sets the start when the member would start at the same moment given only that
                def binds(moment):
                    return next_working_moment(moment, team[member]) == start_date
                if member in last_story and binds(member_states[member]):
                    reasons.append({"kind": "member", "key": last_story[member]})
                for dep_key in config.dependencies.get(story_key, []):
                    if dep_key in story_end_dates and dep_key not in done_keys and binds(story_end_dates[dep_key]):
                        reasons.append({"kind": "dependency", "key": dep_key})
                if start_limit is not None and binds(start_limit):
                    reasons.append({"kind": "start_date", "key": issue["_start_date"]})
                if not reasons and start_date != now:
                    # Nothing queued the story, yet it starts later than now: the plan starts later,
                    # or the member was not working until then
                    plan_first = day_start(config.start_date)
                    if plan_first > now and start_date == next_working_moment(plan_first, team[member]):
                        reasons.append({"kind": "plan_start", "key": ""})
                    else:
                        reasons.append({"kind": "available", "key": ""})

            if progress < 1.0 and hours < total_hours:
                # The done part of a started story takes no capacity. It is drawn before the planned start of
                # the remaining work, so the progress fill of the bar ends where the remaining work starts.
                progress = 1.0 - hours / total_hours
                start_date -= (end_date - start_date) * (progress / (1.0 - progress))

        if member is not None:
            # Only open stories take time from their member
            free_from = next_working_moment(end_date, team[member])
            if free_from is None:
                del member_states[member]
            else:
                member_states[member] = free_from
            if progress < 1.0:
                last_story[member] = story_key
        story_end_dates[story_key] = end_date
        if progress >= 1.0:
            done_keys.add(story_key)

        scheduled.append({
            "key": story_key,
            "title": title,
            "epic": issue.get("_epic", issue_data.NO_EPIC),
            "epic_key": issue.get("_epic_key", ""),
            "assignee": member or assignee_name,
            "auto_assigned": auto_assigned,  # the planner picked the member, not Jira
            "status": status,
            "sprint": sprint,
            "due": issue["fields"].get("duedate") or "",
            "start_date": issue.get("_start_date", ""),  # the Start date from Jira, of the story or its epic
            "created": (issue["fields"].get("created") or "")[:10],
            "implementation_date": issue.get("_implementation_date", ""),
            "implementation_stretches": issue.get("_implementation_stretches", []),
            "implementation_status": config.implementation_status,
            "issue_type":(issue["fields"].get("issuetype") or {}).get("name", ""),
            "issue_type_icon_url": (issue["fields"].get("issuetype") or {}).get("iconUrl", ""),
            "effort": 0 if progress >= 1.0 else hours,
            "total_hours": total_hours,
            "progress": progress,
            # The hours logged in Jira, when the progress comes from them
            "time_spent": issue_data.get_time_spent_hours(issue["fields"]) if from_time_spent else None,
            "points": sp,
            "hours_estimate": issue_data.get_hours_estimate(issue["fields"]),
            "estimated": estimate is not None,
            "start": format_moment(start_date),
            "end": format_moment(end_date),
            "critical_reasons": reasons,
        })

    return scheduled


def critical_texts(story, scheduled_by_key):
    """Return the tooltip lines for the reasons that set the start of a story on the critical path."""
    texts = []
    for r in story.get("critical_reasons", ()):
        if r["kind"] == "start_date":
            texts.append(f"waits for its Start date {r['key']}")
        elif r["kind"] == "plan_start":
            texts.append("starts at the plan start")
        elif r["kind"] == "available":
            texts.append(f"waits for {story['assignee']} to be available")
        elif r["key"] in scheduled_by_key:
            other = scheduled_by_key[r["key"]]
            texts.append(f"after {r['key']} ({other['assignee']})" if r["kind"] == "member"
                         else f"blocked by {r['key']}")
    return texts or ["starts now"]


def critical_path(scheduled):
    """Return the keys of the open stories on the critical path of the plan.

    The path walks back from the open stories that end last, through the member and dependency
    reasons that set the start of each story. The other reasons (start_date, plan_start, available)
    end the chain, as does a story without reasons, which starts now. A story without
    critical_reasons, such as one of a saved plan, has none.
    """
    open_stories = {s["key"]: s for s in scheduled if s["progress"] < 1.0}
    if not open_stories:
        return set()
    last_end = max(parse_moment(s["end"]) for s in open_stories.values())
    todo = [key for key, s in open_stories.items() if parse_moment(s["end"]) == last_end]
    path = set()
    while todo:
        key = todo.pop()
        if key in path:
            continue
        path.add(key)
        todo.extend(r["key"] for r in open_stories[key].get("critical_reasons", ())
                    if r["kind"] in ("member", "dependency") and r["key"] in open_stories)
    return path


def workload_days(scheduled, team, workdays, now):
    """Return the hours of each team member per day, for the workload rows of the chart.

    The result is {name: {"YYYY-MM-DD": [normal, work, off]}}, in the order of [team], with the hours
    rounded to 2 decimals. normal is the member's hours on that weekday while in the team,
    off is normal on a day off or holiday, and work is the planned remaining work of their open stories,
    so AUTO-assigned stories count too. The range runs from now to the last day of the last open story
    of the plan. workdays is not used: as in the planner, the member's hours decide the days they work. A day before now on the first day does not count, and days without normal hours
    are left out, as is a member without any. Without open work of the team, the result is {}.
    """
    open_stories = [s for s in scheduled if s.get("progress", 0) < 1]
    if not any(s["assignee"] in team for s in open_stories):
        return {}
    first = now.date()
    # Up to the end of the plan, also of work outside [team], as team members are free while it runs
    last = max(last_day(s["end"]) for s in open_stories)
    one_day = timedelta(days=1)

    def overlap(day, start, end):
        """Return the part of day that lies in [start, end), as a fraction of the day."""
        lo, hi = max(start, day_start(day)), min(end, day_start(day + one_day))
        return max(0.0, (hi - lo) / one_day)

    result = {}
    for name, avail in team.items():
        days = {}
        d = first
        while d <= last:
            # The member's own hours decide on which days they work, as in the planner, also outside workdays
            normal = avail.get(DAY_KEYS[d.weekday()], 0) if is_in_team(d, avail) else 0
            if normal > 0:
                # A day off is time off
                part = overlap(d, now, day_start(last + one_day))
                off = (normal - hours_on(d, avail)) * part
                normal *= part
            if normal > 0:
                days[d.isoformat()] = [normal, 0.0, off]
            d += one_day
        for s in open_stories:
            if s["assignee"] != name:
                continue
            start, end = parse_moment(s["start"]), parse_moment(s["end"])
            # The done part of a started story is drawn before its remaining work; only the remaining work counts
            start = max(end - (end - start) * (1 - s.get("progress", 0)), now)
            d = start.date()
            while day_start(d) < end:
                if d.isoformat() in days:
                    days[d.isoformat()][1] += hours_on(d, avail) * overlap(d, start, end)
                d += one_day
        if days:
            result[name] = {key: [round(v, 2) for v in values] for key, values in days.items()}
    return result


def workload_budget(team):
    """Return the budget of the members with a max_hours_per_year, for the Workload per developer section.

    The result is {name: {"hours": max_hours_per_year, "in_team": [[first, last], ...]}}, with first and last
    as YYYY-MM-DD or None for an open side; a member without in_team periods has no "in_team". The section
    shows the budget of the dates in view from now on while the member is in the team: max_hours_per_year
    for 12 months, and that part of it for fewer, without the member's planned work. Holidays and days off
    come out of the time that is not in the budget, so they do not lower it.
    """
    result = {}
    for name, avail in team.items():
        if not avail.get("max_hours_per_year"):
            continue
        budget = {"hours": avail["max_hours_per_year"]}
        if avail.get("in_team") is not None:
            budget["in_team"] = [[first.isoformat() if first else None, last.isoformat() if last else None]
                                 for first, last in avail["in_team"]]
        result[name] = budget
    return result


WORKLOAD_MIN_GAP = timedelta(minutes=15)  # the shortest available time that the workload bars show


def workload_segments(scheduled, team, now):
    """Return the workload of each team member as pieces of a bar along the timeline.

    The result is {name: [[start, end, kind, hours]]}, in the order of [team], with start and end as
    YYYY-MM-DD [HH:MM] and kind "work", "off" or "available". A piece of time off also has the number of
    working days of the member in it, as [start, end, "off", hours, days]. Like the planner, a member's hours of a day
    are spread over the whole day, so a story that ends at noon has work up to noon and the rest of
    the day is available. The range is that of workload_days. Days off, holidays and days without
    hours, such as weekends, are time off; days outside the team have no piece. Without open work of
    the team, the result is {}.
    """
    open_stories = [s for s in scheduled if s.get("progress", 0) < 1]
    if not any(s["assignee"] in team for s in open_stories):
        return {}
    last = max(last_day(s["end"]) for s in open_stories)
    one_day = timedelta(days=1)

    result = {}
    for name, avail in team.items():
        # The remaining work of the member's open stories, as in workload_days
        work = []
        for s in open_stories:
            if s["assignee"] == name:
                start, end = parse_moment(s["start"]), parse_moment(s["end"])
                work.append((max(end - (end - start) * (1 - s.get("progress", 0)), now), end))
        work.sort()
        pieces = []
        d = now.date()
        while d <= last:
            lo, hi = max(day_start(d), now), day_start(d + one_day)
            if is_in_team(d, avail) and lo < hi:
                normal = avail.get(DAY_KEYS[d.weekday()], 0)
                # The hours of the day: 0 on a day off
                allowed = hours_on(d, avail)
                if not allowed:
                    pieces.append([lo, hi, "off", normal * ((hi - lo) / one_day), 1 if normal else 0])
                else:
                    normal = allowed
                    cursor = lo
                    for work_start, work_end in work:
                        a, b = max(work_start, cursor), min(work_end, hi)
                        if a >= b:
                            continue
                        if cursor < a:
                            pieces.append([cursor, a, "available", normal * ((a - cursor) / one_day), 0])
                        pieces.append([a, b, "work", normal * ((b - a) / one_day), 0])
                        cursor = b
                    if cursor < hi:
                        pieces.append([cursor, hi, "available", normal * ((hi - cursor) / one_day), 0])
            d += one_day
        # Available time shorter than WORKLOAD_MIN_GAP comes from moments rounded to the minute, such as a
        # story that ends at 13:20 and the next that starts at 13:21, so it is part of the piece next to it
        kept = []
        for i, piece in enumerate(pieces):
            short = piece[2] == "available" and piece[1] - piece[0] < WORKLOAD_MIN_GAP
            if short and kept and kept[-1][1] == piece[0]:
                kept[-1][1] = piece[1]
            elif short and i + 1 < len(pieces) and pieces[i + 1][0] == piece[1]:
                pieces[i + 1][0] = piece[0]
            else:
                kept.append(piece)
        merged = []
        for start, end, kind, hours, days in kept:
            if merged and merged[-1][2] == kind and merged[-1][1] == start:
                merged[-1][1] = end
                merged[-1][3] += hours
                merged[-1][4] += days
            else:
                merged.append([start, end, kind, hours, days])
        if merged:
            result[name] = [[format_moment(start), format_moment(end), kind, round(hours, 2)]
                            + ([days] if kind == "off" else []) for start, end, kind, hours, days in merged]
    return result


def working_days_between(start, end, holidays, workdays=DEFAULT_WORKDAYS):
    """Return the number of weekdays that are not holidays from start up to end.

    The result is negative when end is before start.
    """
    sign = 1
    if end < start:
        start, end, sign = end, start, -1
    days = 0
    d = start
    while d < end:
        if DAY_KEYS[d.weekday()] in workdays and d not in holidays:
            days += 1
        d += timedelta(days=1)
    return sign * days


def epic_spans(stories):
    """Return {epic name: (first start, last end)} for a list of snapshot stories."""
    spans = {}
    for s in stories:
        start, end = spans.get(s["epic"], (s["start"], s["end"]))
        spans[s["epic"]] = (min(start, s["start"]), max(end, s["end"]))
    return spans


def story_age_days(created):
    """Return the number of days from a created date (YYYY-MM-DD) up to today, or None without a date."""
    if not created:
        return None
    try:
        return max((clock.current_date() - date.fromisoformat(created[:10])).days, 0)
    except ValueError:
        return None


HOURS_PER_DAY = 8


def implementation_work_days(stretches, holidays, workdays=DEFAULT_WORKDAYS):
    """Return the working days in the given stretches, or None without stretches.

    Each stretch is [first day, day it moved back] as YYYY-MM-DD, with "" for a stretch that is
    still going on, which counts up to today. Days outside workdays and holidays don't count. A stretch that
    started today, or that ended on the day it started, has 0 days.
    """
    if not stretches:
        return None
    try:
        return sum(max(working_days_between(date.fromisoformat(start[:10]),
                                            date.fromisoformat(end[:10]) if end else clock.current_date(),
                                            set(holidays), workdays), 0)
                   for start, end in stretches)
    except ValueError:
        return None
