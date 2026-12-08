"""jira-smurf: plan Jira stories in a Gantt chart, and export them, from Jira Cloud or Data Center.

The modules, from the bottom up:

- clock: today's date and the current time
- jira_api: the settings and the connection to Jira
- gantt_config: gantt.toml
- issue_data: fetching issues from Jira and reading their fields
- scheduling: the working days of the team and the planner
- plan_store: plan snapshots and budget series
- render: the chart page, the budget and trend charts, and the exports
- configgen: the fields command and --generate-config
- commands: the gantt, velocity, csv and html commands
- serve: the serve command
- cli: the command line

A module uses another one as module.name, so a test that patches module.name reaches every caller.
"""

MODULE_NAMES = ("clock", "jira_api", "gantt_config", "issue_data", "scheduling", "plan_store", "library", "render",
                "configgen", "commands", "serve", "cli")
