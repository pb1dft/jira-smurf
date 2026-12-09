# Changes

The tool has no version numbers yet. This file lists what changed each week, newest first.

## Week of 2026-12-07

### Added

- `serve` can run behind a reverse proxy, also under a path such as `/gantt`, with a working
  **Refresh from Jira** button. Set the name of the chart in `SERVE_ALLOWED_HOSTS` in `.env`, and the
  address to listen on in `SERVE_HOST`, or pass `--allow-host` and `--host`. The server has no login,
  so let the proxy ask for one. The documentation has examples for nginx and Apache. See
  [Behind a reverse proxy](documentation/gantt-chart.md#behind-a-reverse-proxy).
- Jira Data Center and Jira Server (on-premise) are supported, with a personal access token or a
  username and password. The tool detects whether `JIRA_URL` is Jira Cloud or Data Center, or you
  set `JIRA_DEPLOYMENT` in `.env`. See
  [Jira Data Center](documentation/getting-started.md#jira-data-center).
- With `epics_from_jira = true`, the chart takes every open epic of the project from Jira on each run,
  so new epics appear without a change to `gantt.toml`.
- The `components` setting limits the plan to the stories of some Jira components, such as
  `components = ["Checkout", "Warehouse"]`. The `gantt` and `serve` commands
  take `--component NAME`, which can be repeated, and `--all` to choose other components for one run.
- A test checks that the committed demo files are up to date, and the tests cannot reach the network.
- Browser tests open the demo chart and check its controls, and that text from Jira cannot run as
  script. They run when Playwright is installed.
- GitHub Actions runs the tests, with the browser tests, on Python 3.9 and 3.12 on every push and pull
  request. The tests need no Jira and no secrets.
- A **Critical path** checkbox on the Gantt chart outlines the stories that set the end of the plan
  and fades the others, and the epics and spaces without such a story. Their tooltip says why each starts when it does. The outline color is
  `critical_path_color` in `[visuals]`.
- An **Export PDF** button on the Gantt chart saves the whole chart in the current view as one PDF
  page, with the budget charts and the other sections below it. It uses the print dialog of the
  browser, so it needs no extra software.
- A **Workload per developer** section under the Gantt chart shows a bar per team member along the
  timeline: their planned work, interrupted by time off and by available time, so you can see who is
  underbooked and when. In day and week view, weekends and days off are grey, as in the chart, and
  the bars stop for them. In month and quarter view, only an absence of `days_off_bar_from` working
  days or more is grey. Swiping left or right over the bars scrolls the timeline. Click its title to open or close it. `show_workload = false` in `[visuals]` leaves
  it out, and `workload_work_color`, `workload_off_color` and `workload_available_color` set its
  colors.
- The **Budget per epic** section opens and closes in the same way: click its title. It is open at
  first.
- The **Planned end date per run** section also opens and closes as one, with its chart and its
  table. It is closed at first. The table no longer has its own **Show as table** title.
- When using `--history`, a done story of an earlier plan stays in the chart, even when it was never 
  part of the configuration. If it was once on the Gantt, we will keep track of it.
  With `components` or `--component`, only the done stories of those components stay.
- `default_hours` can be a single number or a table, so that each issue type can have it's own default
  estimate. `default_hours.default` sets the hours of the other types, or else 40.
- The available hours next to each name in the **Workload per developer** section count the dates in
  view, which its header shows, so they follow the zoom level and the scrolling of the timeline.
- **Half year** and **Year** zoom buttons on the Gantt chart: Half year shows the months under H1 and H2,
  Year shows the quarters. They fill the view with the next 6 or 12 months from now, and the available
  hours in the workload section are then those of these months. **Fit All** also uses them for a long plan.
- `max_hours_per_year`, such as `max_hours_per_year = 1646`, is the budget of hours a team member works
  in a year. The available hours in the **Workload per developer** section are then that budget for the
  months in view from now on while the member is in the team, 1646 for 12 months and 823 for 6, without
  the planned work.
  The plan does not change. A member can have their own budget. See
  [Team availability](documentation/configuration.md#team-availability).
- A setting such as `holidays` below a `[section]` line in `gantt.toml` stops the run with an error
  that names it. Before, TOML read it as part of that section, and the setting was lost without a
  warning.

### Changed

- The code is in the `smurf` package, in modules from the Jira connection up to the command line;
  `jira_smurf.py` is the command. The chart page is `smurf/templates/gantt.html` with its script in
  `gantt.js`. The commands and their options are the same.
- `pip install .` installs the commands `jira-smurf` and `jira-smurf-import-hours`. The dependencies
  are in `pyproject.toml`; `pip install -r requirements.txt` still works.
- Only the commands read `.env`: from the folder you run them in, and then from the folder of the
  tool. Importing the code, as the tests and the demo do, never reads it.
- The sections above and below the Gantt chart use the font, text sizes, colors and lines of the
  chart. The table under the trend chart has the header and the row lines of the grid of the chart.
- The chart has the DHTMLX Gantt library inside it, so it is one file that opens offline and loads
  nothing from another site. The tool downloads the library once from the DHTMLX CDN, checks its
  SHA-256 against version 9.0.15, and keeps it in `~/.cache/jira-smurf`. A file with another hash is
  refused and the run stops. See [The chart library](documentation/gantt-chart.md#the-chart-library).
- Issue type icons are downloaded over https only, without following redirects, and up to 256 kB. The
  Jira login goes only to the host and port of `JIRA_URL`, no longer to every `atlassian.net` site.
  The icon of a story that left the plan comes from Jira, not from the address in an old snapshot.

### Fixed

- Text from Jira, such as a story title, an epic name or a person's name, can no longer run as script
  in the chart. A title with `</script>` in it could do that, and so could HTML in the names or a
  status name in the tooltip of the **impl** badge.
- `serve` only answers requests for `localhost` and `127.0.0.1`, so another web site cannot read the
  chart or start a refresh by pointing its name at your computer.
- Issue type icons are only downloaded with your Jira login from Jira itself, not from other sites. On
  Jira Cloud, that includes the `atlassian.net` and `jira.com` sites of Atlassian, where icons are. On
  Data Center, that includes Jira's own base URL on the same host, over https or the scheme of
  `JIRA_URL`.
- In the CSV export, a text value that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets
  a `'` before it, so a spreadsheet does not run it as a formula.
- `import_hours.py` only looks for Qics worklogs in the projects of the budget epics.
- **Compare with plan** counts the stories that should be done by now on the day of the chart, not on
  the day it is opened, so a chart says the same every day.
- The team member filter also hides stories of others under **No longer in the plan**, and the Hours
  column of an epic counts only the stories shown, as the Points column does. The counts on the member
  badges and in the search only include stories no longer in the plan while the chart shows them.
  Hours are rounded half up the same way on the page and in the generated chart, so 7.25 hours shows
  as 7.3h before and after a filter.
- The HTML export names its encoding, so a web server that sends none no longer garbles accents.
- Issue type icons are only put in the chart with a plain image type, so a web server that gives
  an icon cannot add script to the chart through its content type.
- Issue keys in `gantt.toml` and `hours.toml`, and `JIRA_PROJECT`, must look like keys, such as
  `SHOP-12` and `SHOP`, so a shared configuration file cannot send your token to other parts of Jira.
- `depends_on = "SHOP-1"`, one key as text, works like `depends_on = ["SHOP-1"]`. Keys in
  `gantt.toml` may be lowercase, such as `shop-12`.
- `serve` does not let other web sites show the chart in a frame.
- A warning says when `JIRA_URL` does not use https. `import_hours.py` checks the Jira settings
  in `.env` before it starts, as the other commands do.
- When a refresh in `serve` waits for one that is already running, it shows that refresh's error if
  it failed. A refresh also says so when the chart cannot be stored in the `--history` folder, and a
  port in use stops `serve` at once, before it fetches from Jira.
- The tests and the demo do not read `.env`, so your own settings cannot change their result.
- When comparing to an earlier baseline, Done stories that were part of that plan but no longer part 
  of the config were not shown. Jira smurf now shows all Done stories that were part of earlier runs.

## Week of 2026-11-30

### Changed

- Only the remaining work of a started story is planned, and never before today. The done part takes
  no time from anyone and is drawn just before the remaining work.
- The planner works in parts of a day: a story can end during a day, and the next story of that
  person starts at that moment. The hours left on the last day of a story are no longer lost.
- The Moved column shows whole working days. The `moved_rounding` setting in `[visuals]` sets
  another step, such as `0.1` for one decimal.
- Open work is planned from the moment the chart is made, not from the start of the day. The today
  marker shows that moment, with its date as label, such as `Dec-01`, and the **Today** button
  scrolls to it.

### Added

- The HTML export gives each row the color of its status from `[status_colors]`, as the Gantt chart
  does. It reads `gantt.toml`, or the file given with `-c`.
- Budget charts below the Gantt chart: a line chart per epic with the Baseline, Spent and EAC in
  hours per week. Epics with a status in `budget_statuses` show a chart, and **Show done stories**
  shows all of them. The `[visuals]` settings `show_trend` and `show_budget` turn the trend chart
  and the budget charts off.
- `import_hours.py` copies the hours of a Qics export to Jira worklogs on epics. It makes a dry run
  unless `--apply` is given. Rows before 2 November 2026 are never imported.
- The `[columns]` table sets the columns of the chart and of the exports, their order and their
  titles. The chart can also show the assignee, the due date, the planned dates and the hours left.
- A story without points uses its Original estimate from Jira. When both estimates are set,
  `estimate_source = "hours"` uses the Original estimate. The default, `"points"`, uses story
  points.
- The `show_age` setting hides the age badge of open stories with `show_age = false`.
- A read-only API token with the scope `read:jira-work` works. The tool sends its calls through the
  Atlassian gateway when the token has scopes. The getting started page explains how to make one.
- Pointing at the red diamond of a due date shows the date, such as "Due 2026-12-09".
- The `demo` folder builds a chart from made-up Jira data, without a Jira connection, and makes the
  README screenshot again with one command.
- The `progress_from_time_spent` setting uses the hours logged in Jira as the progress of an open
  story. The tooltip shows those hours against the estimate.
- `--generate-config` writes a first `gantt.toml` from Jira, with the team, the statuses, the open
  epics, the story points field and the sprint field. It never overwrites an existing file.

### Fixed

- A chart on another web server than `serve`, such as a Google Apps Script web app, no longer shows
  the **Refresh from Jira** button, which did not work there.

### Removed

- The `csv` and `html` exports always have every story, because a hidden story is easy to miss.
  `JIRA_EXCLUDE_STATUSES` no longer leaves statuses out, and `JIRA_HIGHLIGHT_RULES` no longer colors
  rows. A run warns when either variable is still set.

## Week of 2026-11-23

### Added

- The **Today** button, left of the search box, scrolls the timeline to the current day.
- The **Compare with plan** list compares the chart with any earlier plan. The chart URL stores your
  selection as `?compare=YYYY-MM-DD`.
- The date header marks holidays and the days off of team members. An absence of five working days
  or more is one bar.
- Each Jira space has a header row above its epics, with `use_backlog_order`. The table under the
  trend chart has the same rows, and its row for the whole plan is bold.
- For a story that is done since the compared plan, the Moved column shows how much earlier or later
  it finished.
- Clicking an epic in the Story column collapses or expands it.
- New settings: `workdays`, `group_by_space`, and in `[visuals]` `days_off_bar_from`, `holiday_icon`
  and `enable_vacation_banners`.
- The `issue_types` setting plans other Jira issue types too, such as bugs and tasks. The default is
  only stories, because bugs are normally part of the overhead in the velocity.

### Changed

- An open story waits for its Start date in Jira, or for the Start date of its epic.
- With `use_backlog_order`, the epics are sorted by Jira space and then by rank, and the stories of
  an epic follow the Jira rank.
- The timeline has 300 pixels of room after the last bar, so the text next to it can be read.
- `--since` only picks the plan to compare with when the chart opens. The **Show changes since …**
  checkbox is gone.
- The `velocity` output names the type of the finished issues without points, such as "2 finished
  bugs".

### Fixed

- The vertical line under the mouse stays under the mouse after you scroll the Day or Week view.
- Fit All marks its own button, not the button of the scale it picked.
- With done stories hidden, the plan of an epic no longer looks later than it is.
- An epic without stories no longer makes its space look much later in the Moved column.

## Week of 2026-11-16

### Added

- A search also shows the stories that a filter hides, such as done stories.
- The rows that a search finds have a frame in the search color, set with `search_color`.
- `behind_baseline_blink` makes the outline of a story behind the baseline blink.
- The output of `velocity` has a Stories column.

### Changed

- A run is much faster: the status history comes from Jira in one call, and the stories and icons
  are fetched 4 at a time.
- The whole row under the mouse is darker.
- The info popup shows only over a bar or a title, just under the row.
- The baseline bar has the dark shade of the bar color.
- The search count is under the search box, so the box no longer moves.
- A failed refresh shows as one red line under the button, with a × to close it.
- The points in the output of `velocity` have one decimal.

### Fixed

- The date next to a bar is its last day, not the day after.
- Only a click on a bar opens the story in Jira, not a click on the text next to it.

## Week of 2026-11-09

### Added

- `[[badges]]` mark the epics where a Jira field has a value, such as a "Paid Feature" checkbox. The
  search finds epics by their badges.
- The `exclude` setting leaves stories or whole projects out of the chart.
- The `[visuals]` section, with `past_due_blink`, `past_due_color` and `behind_baseline_color`.
- `gantt.example.toml` has the holidays of 2028.

### Changed

- The `impl` badge counts only the days in the implementation status or a later one.
- A story assigned to someone outside the team stays with that person, on their own row.
- Stories without an epic are at the top of the chart.
- A story behind the baseline has a yellow outline, not a red one.
- The search is faster, because it waits until you stop typing.
- A filter keeps the scale you picked and the dates in view.
- A printed chart keeps its bar colors and row backgrounds.
- The tool warns when it cannot read the list of Jira fields.

### Fixed

- The blinking red outline on work that ends after its due date is back.

## Week of 2026-11-02

### Added

- The `serve` command shows the chart on this computer, with a **Refresh from Jira** button.
- The `implementation_status` setting adds an `impl` badge to stories in implementation.
- Open stories show their age in a badge.

### Changed

- The Points column shows story points as badges, and epic rows have a blue-grey background.
- The Story point estimate field is used when a story has no story points.
- `use_backlog_order` also orders the epic rows.

### Removed

- The Rank column, the Sprint filter, and the `order_epics_by_rank` and `assign_by_epic` settings.
- The blinking red outline on work past its due date was removed by mistake. It came back the next
  week.

## Week of 2026-10-26

### Added

- The first version exports the stories of a project as CSV or as an HTML table, and plans them in a
  Gantt chart.
- The plan takes days off, holidays, `in_team` periods and `auto_assign` into account.
- Dependencies come from `depends_on` and from Jira links, and the chart draws them as arrows.
- `--history` stores each plan, `--since` compares with an earlier one, and a trend chart shows the
  end dates of the epics.
- Done stories are placed on the days they were worked on, from their Jira history.
- `use_backlog_order` plans in Jira backlog order, with started and sprint stories first.
- Due dates show as red diamonds, and work that ends later has a blinking red outline.
- An epic without stories shows from its Start date to its Due date.
- The chart has row colors per status, Jira issue type icons, Points and Sprint columns, a team
  member filter, and Collapse all and Expand all buttons.
- The `velocity` command measures the hours per story point.
- `generate-gantt.sh` uses the Python of `.venv` when there is one.
- The documentation explains velocity and how to share a chart from Google Drive.
