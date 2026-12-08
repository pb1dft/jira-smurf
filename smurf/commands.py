"""The gantt, velocity, csv and html commands."""

import csv
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import clock, jira_api, gantt_config, issue_data, scheduling, plan_store, library, render


def run_gantt(config_path, history_dir=None, since=None, components=None):
    """Fetch the configured stories, schedule them and print a Gantt chart as HTML.

    With history_dir, the plan is also stored there as plan-YYYY-MM-DD.json, and the chart
    shows the trend over all snapshots. With since, the chart also shows the changes since an
    earlier snapshot: since is a date, or "last" for the latest snapshot before the current day.
    components replaces the components of the configuration file: a list of names, or [] for all
    components. None keeps the configuration file's.
    """
    jira_api.forget_failed_lookups()
    config = gantt_config.load_gantt_config(config_path)
    if components is not None:
        config.components = tuple(dict.fromkeys(name.strip() for name in components if name.strip()))
    if config.components:
        config.components = issue_data.check_components(config.components, list(config.epics) + list(config.stories))
        print(f"Planning the components {', '.join(config.components)}", file=sys.stderr)
    if config.epics_from_jira:
        # The open epics of the project come after those of [epics], in Jira rank order
        jira_epics = [key for key, _ in issue_data.fetch_open_epics() if not gantt_config.is_excluded(key, config.exclude)]
        added = [key for key in jira_epics if key not in config.epics]
        config.epics = list(config.epics) + added
        print(f"Found {len(jira_epics)} open {'epic' if len(jira_epics) == 1 else 'epics'} in Jira, "
              f"{len(added)} of them not in [epics]", file=sys.stderr)

    # The Jira field list gives the id of the Start date field: an open story or epic with a Start date
    # is not planned before it. It also gives the names of the badge fields.
    jira_fields = issue_data.fetch_jira_fields()
    start_date_field = issue_data.find_start_date_field(jira_fields)

    # Fetch the stories of the epics, the single stories and the sprint stories, PARALLEL_CALLS calls
    # at a time. The results are added below in this order, as when they were fetched one by one.
    include_sprints = config.include_open_sprints or config.include_future_sprints
    with ThreadPoolExecutor(max_workers=jira_api.PARALLEL_CALLS) as pool:
        if config.epics:
            print(f"Fetching the stories of {len(config.epics)} "
                  f"{'epic' if len(config.epics) == 1 else 'epics'}...", file=sys.stderr)
        epic_results = pool.map(lambda key: issue_data.fetch_stories_for_epic(key, start_date_field, config.issue_types,
                                                                   config.components),
                                config.epics)
        if config.stories:
            print(f"Fetching {len(config.stories)} individual stories...", file=sys.stderr)
        individual_result = pool.submit(issue_data.fetch_stories_by_keys, config.stories,
                                                start_date_field=start_date_field) if config.stories else None
        if include_sprints:
            print("Fetching sprint stories...", file=sys.stderr)
        sprint_result = (pool.submit(issue_data.fetch_sprint_stories, config.include_open_sprints,
                                     config.include_future_sprints, start_date_field, config.issue_types,
                                     config.components)
                         if include_sprints else None)
        epic_results = list(epic_results)

    # Expand epics into stories
    ordered_keys = []
    story_data = {}
    empty_epics = []
    for epic_key, epic_issues in zip(config.epics, epic_results):
        if not epic_issues:
            empty_epics.append(epic_key)
            continue
        print(f"  Found {len(epic_issues)} stories in {epic_key}", file=sys.stderr)
        for issue in epic_issues:
            key = issue["key"]
            if key not in story_data:
                ordered_keys.append(key)
                story_data[key] = issue

    # Add individual stories
    if individual_result:
        individual = individual_result.result()
        for key in config.stories:
            if key in individual and key not in story_data:
                ordered_keys.append(key)
                story_data[key] = individual[key]

    # Add stories in open and future sprints
    if sprint_result:
        added = 0
        for issue in sprint_result.result():
            key = issue["key"]
            if key not in story_data:
                ordered_keys.append(key)
                story_data[key] = issue
                added += 1
        print(f"  Added {added} stories from sprints", file=sys.stderr)

    # Leave out the stories of the exclude list
    if config.exclude:
        excluded = [key for key in ordered_keys if gantt_config.is_excluded(key, config.exclude)]
        for key in excluded:
            ordered_keys.remove(key)
            del story_data[key]
        if excluded:
            print(f"Excluded {len(excluded)} {'story' if len(excluded) == 1 else 'stories'}: "
                  f"{', '.join(excluded)}", file=sys.stderr)

    # A done story of an earlier plan stays in the chart, even when the configuration no longer finds
    # it, such as a bug of a sprint that has closed. They come from Jira in searches of up to
    # jira_api.SEARCH_KEYS_CHUNK keys. Any issue type stays, as a story listed by its key can be of any
    # type. With components, only those of the components stay, as a plan of other components may be in
    # the history.
    saved_snapshots = plan_store.load_snapshots(history_dir) if history_dir else []
    earlier_keys = [key for key in plan_store.earlier_story_keys(saved_snapshots, story_data, clock.current_date())
                    if not gantt_config.is_excluded(key, config.exclude)]
    if earlier_keys:
        print(f"Checking {len(earlier_keys)} {'story' if len(earlier_keys) == 1 else 'stories'} "
              f"of earlier plans...", file=sys.stderr)
        earlier_issues = issue_data.fetch_stories_by_keys(earlier_keys, warn_missing=False,
                                                          start_date_field=start_date_field)
        wanted = {name.lower() for name in config.components}
        kept = 0
        for key in earlier_keys:
            issue = earlier_issues.get(key)
            if not issue:
                continue
            fields = issue.get("fields", {})
            status = (fields.get("status") or {}).get("name", "")
            own = {(c.get("name") or "").lower() for c in fields.get("components") or []}
            if config.statuses.get(status.lower(), 0) >= 1.0 and (not wanted or own & wanted):
                ordered_keys.append(key)
                story_data[key] = issue
                kept += 1
        print(f"  Kept {kept} done {'story' if kept == 1 else 'stories'} of earlier plans", file=sys.stderr)

    # Fetch any dependency targets not already in the scheduled set
    dep_keys_needed = set()
    for deps in config.dependencies.values():
        for dep_key in deps:
            if dep_key not in story_data and not gantt_config.is_excluded(dep_key, config.exclude):
                dep_keys_needed.add(dep_key)
    if dep_keys_needed:
        print(f"Fetching {len(dep_keys_needed)} dependency stories...", file=sys.stderr)
        dep_issues = issue_data.fetch_stories_by_keys(list(dep_keys_needed), start_date_field=start_date_field)
        for key in dep_keys_needed:
            if key not in dep_issues or key in story_data:
                continue
            issue = dep_issues[key]
            status = issue["fields"].get("status", {}).get("name", "")
            progress = config.statuses.get(status.lower(), 0)
            if progress >= 1.0:
                print(f"  Dependency {key} is done ({status}), skipping", file=sys.stderr)
                continue
            ordered_keys.append(key)
            story_data[key] = issue

    # Add the dependencies from Jira links to those of the configuration file
    if config.dependency_links:
        linked = issue_data.link_dependencies(list(story_data.values()), config.dependency_links)
        count = sum(len(firsts) for firsts in linked.values())
        if count:
            print(f"Found {count} {'dependency' if count == 1 else 'dependencies'} in Jira links", file=sys.stderr)
        for key, firsts in linked.items():
            current = config.dependencies.get(key, [])
            config.dependencies[key] = current + sorted(firsts - set(current))

    # A story does not wait for an excluded story
    if config.exclude:
        config.dependencies = {key: [dep for dep in deps if not gantt_config.is_excluded(dep, config.exclude)]
                               for key, deps in config.dependencies.items()}

    # Resolve epics and attach to issue dicts
    epic_cache = {}
    for issue in story_data.values():
        issue["_epic"] = issue_data.resolve_epic_for_issue(issue, epic_cache)
        issue["_epic_key"] = issue_data.epic_key_of(issue["fields"])

    # Read the start and due dates of the epics. An epic without stories is shown with these dates.
    epic_keys = list(dict.fromkeys(list(config.epics) + [issue["_epic_key"] for issue in story_data.values()
                                                         if issue.get("_epic_key")]))
    epics_info = {}
    if epic_keys:
        print(f"Fetching the dates of {len(epic_keys)} epics...", file=sys.stderr)
        field_names = {field["id"]: field.get("name", field["id"]) for field in jira_fields if field.get("id")}
        for badge in config.badges:
            if jira_fields and badge["field"] not in field_names:
                print(f"Warning: badge field {badge['field']} is not a field in Jira, "
                      f"so no epic gets this badge", file=sys.stderr)
        epics_info = issue_data.fetch_epics(epic_keys, start_date_field, config.badges, field_names)

    # With components, an epic is shown when it has stories in the plan, or else one of those components itself
    epics_with_stories = {issue.get("_epic_key") for issue in story_data.values()}
    wanted_components = {name.lower() for name in config.components}

    def epic_in_scope(key):
        own = {name.lower() for name in epics_info.get(key, {}).get("components", [])}
        return not config.components or key in epics_with_stories or bool(own & wanted_components)

    # An open story is not planned before its Start date in Jira, or without one, that of its epic
    for issue in story_data.values():
        story_start = (issue["fields"].get(start_date_field) or "")[:10] if start_date_field else ""
        epic_start = epics_info.get(issue.get("_epic_key", ""), {}).get("start", "")
        issue["_start_date"] = story_start or epic_start

    # The status history is needed for the done stories, and for the open stories that are at the
    # implementation status or a later one: only those can have spent time there
    def progress_of(key):
        return config.statuses.get(story_data[key]["fields"].get("status", {}).get("name", "").lower(), 0)

    done_keys = [key for key in ordered_keys if progress_of(key) >= 1.0]
    open_keys = []
    if config.implementation_status:
        impl_progress = config.statuses[config.implementation_status.lower()]
        open_keys = [key for key in ordered_keys if impl_progress <= progress_of(key) < 1.0]
    status_changes = {}
    if done_keys or open_keys:
        print(f"Fetching the status history of {len(done_keys)} done and {len(open_keys)} open "
              f"{'story' if len(done_keys) + len(open_keys) == 1 else 'stories'}...", file=sys.stderr)
        status_changes = issue_data.fetch_all_status_changes([story_data[key] for key in done_keys + open_keys])

    # Place done stories on the days they were worked on, from their status history
    done_dates = {}
    for key in done_keys:
        dates = issue_data.work_dates(status_changes[key], config.statuses, config.work_start_progress)
        if dates:
            done_dates[key] = dates
    missing = len(done_keys) - len(done_dates)
    if missing:
        print(f"  {missing} done {'story has' if missing == 1 else 'stories have'} no change to a done status "
              f"in the history, so the plan start is used", file=sys.stderr)

    # The weekly Spent and EAC of each charted epic. A done story left the ETC on the day it was done.
    budget = []
    if config.visuals["show_budget"] and config.components:
        # The worklogs of an epic are of all its stories, so they cannot be compared with the stories of some components
        print("No budget charts: with components, the hours spent on an epic also cover the stories of "
              "other components", file=sys.stderr)
    elif config.visuals["show_budget"]:
        budget_keys = [key for key in config.epics if key in epics_info and epic_in_scope(key)]
        if budget_keys:
            print(f"Fetching the worklogs of {len(budget_keys)} {'epic' if len(budget_keys) == 1 else 'epics'}...",
                  file=sys.stderr)
            worklog_hours = issue_data.fetch_epic_worklog_hours(budget_keys)
            stories_by_epic = {epic_key: [story_data[key] for key in ordered_keys
                                          if story_data[key].get("_epic_key") == epic_key]
                               for epic_key in budget_keys}
            done_days = {}
            for epic_stories in stories_by_epic.values():
                for story in epic_stories:
                    if story["key"] in done_keys:
                        found = issue_data.work_dates(status_changes[story["key"]], config.statuses, config.work_start_progress)
                        done_days[story["key"]] = found[1] if found else date.fromisoformat(
                            story["fields"]["created"][:10])
            budget = plan_store.budget_series_list(epics_info, stories_by_epic, done_days, worklog_hours,
                                        config.velocity, clock.current_date(), config.estimate_source)
            unestimated = [key for series in budget
                           if series["status"].lower() in config.budget_statuses for key in series["unestimated"]]
            if unestimated:
                print(f"Warning: {len(unestimated)} open {'story' if len(unestimated) == 1 else 'stories'} of "
                      f"charted epics {'has' if len(unestimated) == 1 else 'have'} no estimate, so the budget charts "
                      f"count {'it' if len(unestimated) == 1 else 'them'} as 0 hours: {', '.join(unestimated)}",
                      file=sys.stderr)

    # Find the stretches open stories spent in the implementation status or a later one
    for key in open_keys:
        stretches = issue_data.implementation_stretches(status_changes[key], config.implementation_status, config.statuses)
        if stretches:
            story_data[key]["_implementation_date"] = stretches[0][0].isoformat()
            story_data[key]["_implementation_stretches"] = [
                [start.isoformat(), end.isoformat() if end else ""] for start, end in stretches]

    # The planner takes stories in this order
    schedule_keys = ordered_keys
    if config.use_backlog_order and ordered_keys:
        print("Fetching the backlog order...", file=sys.stderr)
        positions = issue_data.fetch_backlog_order(ordered_keys)
        schedule_keys = sorted(ordered_keys, key=lambda key: positions.get(key, len(positions)))

    now = clock.current_time()
    scheduled = scheduling.schedule_stories(config, story_data, schedule_keys, done_dates, now)
    # The story rows follow the Jira rank with use_backlog_order, else the configuration file
    row_position = {key: i for i, key in enumerate(schedule_keys)}
    scheduled.sort(key=lambda s: row_position[s["key"]])
    print(f"Scheduled {len(scheduled)} stories.", file=sys.stderr)
    compare_date = None
    snapshots = []
    if history_dir:
        today = clock.current_date()
        current = plan_store.plan_snapshot(scheduled, config.statuses, today)
        snapshots = [snap for snap in saved_snapshots if snap["date"] != current["date"]]
        snapshots.append(current)
        if since:
            baseline = plan_store.pick_baseline(snapshots, today, None if since == "last" else since)
            if baseline:
                compare_date = baseline["date"]
                print(f"Comparing with the snapshot of {compare_date}.", file=sys.stderr)
            else:
                print(f"No earlier snapshot in {history_dir}, so there are no changes to show.", file=sys.stderr)
        os.makedirs(history_dir, exist_ok=True)
        snapshot_path = os.path.join(history_dir, f"plan-{current['date']}.json")
        with open(snapshot_path, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=1)
        print(f"Wrote {snapshot_path}", file=sys.stderr)

    # Stories that left the plan come from older snapshots. An icon address in a snapshot file is not
    # trusted, as anyone who can write the file could make the chart fetch any address: a story gets the
    # icon of its type from the stories of this run, or else its icon from Jira.
    removed = plan_store.removed_stories(snapshots, {s["key"] for s in scheduled}, clock.current_date())
    if removed:
        type_icons = {s["issue_type"].lower(): s["issue_type_icon_url"] for s in scheduled
                      if s.get("issue_type") and s["issue_type_icon_url"]}
        for r in removed:
            r["issue_type_icon_url"] = type_icons.get((r.get("issue_type") or "").lower(), "")
        untyped = [r for r in removed if not r.get("issue_type_icon_url")]
        if untyped:
            found = issue_data.fetch_stories_by_keys([r["key"] for r in untyped], warn_missing=False)
            for r in untyped:
                if r["key"] not in found:
                    print(f"Warning: story {r['key']} is no longer in Jira, so it has no type icon", file=sys.stderr)
                issue_type = (found.get(r["key"], {}).get("fields", {}).get("issuetype")) or {}
                r["issue_type"] = issue_type.get("name", "")
                r["issue_type_icon_url"] = issue_type.get("iconUrl", "")

    roadmap_epics = []
    out_of_scope = [key for key in empty_epics if not epic_in_scope(key)]
    if out_of_scope:
        print(f"Left out {len(out_of_scope)} {'epic' if len(out_of_scope) == 1 else 'epics'} without stories in "
              f"the components {', '.join(config.components)}", file=sys.stderr)
    for key in empty_epics:
        if key in out_of_scope:
            continue
        info = epics_info.get(key)
        if not info or not (info["start"] or info["due"]):
            print(f"Warning: epic {key} has no stories and no start or due date, skipping", file=sys.stderr)
            continue
        if info["start"] and info["due"] and info["start"] > info["due"]:
            print(f"Warning: epic {key} starts after its due date, showing only its due date", file=sys.stderr)
            info = dict(info, start=info["due"])
        print(f"  Epic {key} has no stories yet, showing its dates from Jira", file=sys.stderr)
        roadmap_epics.append(info)

    # The epic rows follow the configuration file, or with use_backlog_order their Jira rank. With
    # group_by_space, they are sorted by the name of their Jira space first, so each space has its epics together.
    epic_order = list(config.epics)
    if config.use_backlog_order and epic_keys:
        print("Fetching the rank of the epics...", file=sys.stderr)
        epic_positions = issue_data.fetch_backlog_order(epic_keys)

        def epic_sort_key(key):
            rank = epic_positions.get(key, len(epic_positions))
            if not config.group_by_space:
                return rank
            space = epics_info.get(key, {}).get("space", "")
            return (space == "", space.lower(), rank)
        epic_order = sorted(epic_keys, key=epic_sort_key)

    # Put the Jira issue type icons into the page, so it shows them without a Jira login
    epic_icon_url = issue_data.find_epic_icon_url(story_data.values())
    icon_urls = [s["issue_type_icon_url"] for s in scheduled if s["issue_type_icon_url"]]
    icon_urls += [r["issue_type_icon_url"] for r in removed if r.get("issue_type_icon_url")]
    if epic_icon_url:
        icon_urls.append(epic_icon_url)
    # The avatars of the spaces, for their header rows
    if config.use_backlog_order and config.group_by_space:
        icon_urls += [info["space_avatar"] for info in epics_info.values() if info.get("space_avatar")]
    icon_images = {}
    if icon_urls:
        print(f"Downloading {len(set(icon_urls))} issue type icons...", file=sys.stderr)
        icon_images = issue_data.fetch_icon_images(icon_urls)

    # The chart library goes inside the page, so it loads nothing from outside
    try:
        library_files = library.library_files()
    except library.LibraryError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    # The workload section shows the members of the Team member filter: those with stories in the chart
    assignees = {s["assignee"] for s in scheduled}
    workload_team = {name: avail for name, avail in config.team.items() if name in assignees}
    render.write_gantt_html(scheduled, config.statuses, config.dependencies, config.holidays, config.status_colors,
                     compare_date, snapshots, removed, icon_images, epic_icon_url, epics_info, roadmap_epics,
                     epic_order,
                     config.visuals, group_by_space=config.use_backlog_order and config.group_by_space,
                     keep_story_order=config.use_backlog_order, team=config.team, workdays=config.workdays,
                     now=now, show_age=config.show_age, columns=config.columns, budget=budget,
                     budget_statuses=config.budget_statuses,
                     workload=(scheduling.workload_days(scheduled, workload_team, config.workdays, now)
                               if config.visuals["show_workload"] else None),
                     workload_segments=(scheduling.workload_segments(scheduled, workload_team, now)
                                        if config.visuals["show_workload"] else None),
                     library_files=library_files)


def run_velocity(config_path, weeks):
    """Print the hours per story point of the team in each of the last full weeks, and in total.

    The hours are the team hours from the configuration file, without days off and holidays.
    The points are those of stories assigned to a team member that moved to a done status.
    A story with only an Original estimate counts as its hours divided by the configured velocity.
    A story without either counts as its hours in default_hours divided by that velocity.
    """
    config = gantt_config.load_gantt_config(config_path)
    end = clock.current_date() - timedelta(days=clock.current_date().weekday())  # Monday of the current week
    start = end - timedelta(weeks=weeks)

    print(f"Fetching the stories finished from {start} to {end - timedelta(days=1)}...", file=sys.stderr)
    week_starts = [start + timedelta(weeks=i) for i in range(weeks)]
    points = {w: 0.0 for w in week_starts}
    pointed = {w: 0 for w in week_starts}
    unpointed = {w: 0 for w in week_starts}
    unpointed_types = {}  # the number of issues without points per issue type, such as {"Bug": 2}
    from_hours = 0  # finished stories without points that count by their Original estimate
    for issue in issue_data.fetch_finished_stories(start, end, config.issue_types):
        fields = issue["fields"]
        if issue_data.get_assignee(fields) not in config.team:
            continue
        done = issue_data.done_day(fields) or start
        week = done - timedelta(days=done.weekday())
        if week not in points:
            continue
        story_points = issue_data.get_story_points_numeric(fields)
        hours_estimate = issue_data.get_hours_estimate(fields)
        if story_points is None and hours_estimate is not None:
            pointed[week] += 1
            from_hours += 1
            story_points = hours_estimate / config.velocity
        elif story_points is None:
            unpointed[week] += 1
            issue_type = (fields.get("issuetype") or {}).get("name") or "Story"
            unpointed_types[issue_type] = unpointed_types.get(issue_type, 0) + 1
            story_points = issue_data.default_hours_for(fields, config) / config.velocity
        else:
            pointed[week] += 1
        points[week] += story_points

    def team_hours(first_day):
        return sum(scheduling.hours_on(first_day + timedelta(days=i), avail)
                   for avail in config.team.values() for i in range(7))

    def ratio(hours, pts):
        return f"{hours / pts:.1f}" if pts else "-"

    print(f"{'Week':<10}  {'Hours':>6}  {'Stories':>7}  {'Points':>6}  {'Hours/point':>11}  {'No points':>9}")
    total_hours = total_points = total_pointed = total_unpointed = 0
    for week in week_starts:
        hours = team_hours(week)
        iso_year, iso_week, _ = week.isocalendar()
        label = f"{iso_year}-W{iso_week:02d}"
        print(f"{label:<10}  {hours:>6g}  {pointed[week]:>7}  {points[week]:>6.1f}  "
              f"{ratio(hours, points[week]):>11}  {unpointed[week]:>9}")
        total_hours += hours
        total_points += points[week]
        total_pointed += pointed[week]
        total_unpointed += unpointed[week]
    print(f"{'Total':<10}  {total_hours:>6g}  {total_pointed:>7}  {total_points:>6.1f}  "
          f"{ratio(total_hours, total_points):>11}  {total_unpointed:>9}")
    print()
    if total_points:
        print(f"Velocity over the last {weeks} weeks: {total_hours / total_points:.1f} hours per story point. "
              f"{config_path} uses {config.velocity}.")
    else:
        print(f"No stories with story points were finished in the last {weeks} weeks.")
    if from_hours:
        print(f"{from_hours} finished {'story' if from_hours == 1 else 'stories'} had an Original estimate but no "
              f"story points. {'It counts' if from_hours == 1 else 'Each counts'} as its estimated hours divided by "
              f"velocity {config.velocity:g}.")
    if total_unpointed:
        order = [name.lower() for name in config.issue_types]
        names = sorted(unpointed_types, key=lambda name: order.index(name.lower()) if name.lower() in order else len(order))
        counts = [f"{unpointed_types[name]} finished {issue_data.issue_type_noun(name, unpointed_types[name])}" for name in names]
        listed = counts[0] if len(counts) == 1 else ", ".join(counts[:-1]) + " and " + counts[-1]
        rules = []
        for name in names:
            hours = config.default_hours_by_type.get(name.lower())
            if hours is not None:
                rules.append(f"A {name} counts as {hours / config.velocity:.1f} points: its {hours:g} hours in default_hours "
                             f"divided by velocity {config.velocity:g}.")
        default = (f"{config.default_hours / config.velocity:.1f} points: "
                   f"default_hours {config.default_hours:g} divided by velocity {config.velocity:g}.")
        if not rules:
            rules.append(f"Each counts as {default}")
        elif any(name.lower() not in config.default_hours_by_type for name in names):
            rules.append(f"The others count as {default}")
        print(f"{listed} had no story points. {' '.join(rules)}")


def run_export(fmt, config_path=None):
    """Fetch all stories of the project and print them as CSV or as an HTML table.

    The columns, their titles and the colors of the HTML rows come from [columns] and [status_colors]
    of config_path, or of gantt.toml when no path is given and that file exists.
    """
    for name in ("JIRA_EXCLUDE_STATUSES", "JIRA_HIGHLIGHT_RULES"):
        if os.environ.get(name):
            print(f"Warning: {name} in .env is no longer read; the export has every story, "
                  f"and the HTML export takes its colors from [status_colors] in gantt.toml",
                  file=sys.stderr)
    status_colors, columns = {}, gantt_config.DEFAULT_COLUMNS
    if config_path or os.path.exists("gantt.toml"):
        config = gantt_config.load_gantt_config(config_path or "gantt.toml")
        status_colors, columns = config.status_colors, config.columns
    print(f"Fetching stories from {jira_api.settings().project}...", file=sys.stderr)
    issues = issue_data.fetch_stories()
    print(f"Found {len(issues)} stories.", file=sys.stderr)

    # Build rows and resolve epics
    epic_cache = {}
    rows = []
    for issue in issues:
        key = issue["key"]
        status = issue["fields"].get("status", {}).get("name", "")
        epic_name = issue_data.resolve_epic_for_issue(issue, epic_cache)

        hours = issue_data.get_hours_estimate(issue["fields"])
        rows.append({
            "epic": epic_name,
            "story_id": key,
            "title": issue["fields"]["summary"],
            "status": status,
            "sprint": issue_data.get_sprint(issue["fields"]),
            "points": issue_data.get_story_points(issue["fields"]),
            "hours": "" if hours is None else f"{hours:g}".replace(".", ","),
            "assignee": issue_data.get_assignee(issue["fields"]),
        })

    if fmt == "html":
        # Sort by sprint first (empty sprint last), then epic, then story key
        rows.sort(key=lambda r: (r["sprint"] == "", r["sprint"], r["epic"], r["story_id"]))
        render.write_html(rows, columns["export"], status_colors, columns["titles"])
    else:
        # CSV: sort by epic, then story key
        rows.sort(key=lambda r: (r["epic"], r["story_id"]))
        writer = csv.writer(sys.stdout, delimiter=";")
        writer.writerow([columns["titles"][name] for name in columns["export"]])
        writer.writerows([render.csv_cell(row[name]) for name in columns["export"]] for row in rows)
