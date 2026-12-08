# Importing hours from Qics

`import_hours.py` copies the hours of a Qics (time registration) export into Jira as worklogs on
epics. Each Qics row becomes a worklog on the Jira epic mapped to that row’s budget.

```
python3 import_hours.py Production-2026-12-04.xlsx --config hours.toml
```

The script uses `openpyxl` to read Excel files. Run `pip install -r requirements.txt` to install the
dependency if you set up the project before it was added.

The script uses the Jira settings in `.env`, as the chart does: `JIRA_URL`, `JIRA_API_TOKEN`, and on
Jira Cloud `JIRA_EMAIL`. It does not need `JIRA_PROJECT`. It checks these settings before it starts.

## Write access to Jira

Unlike the Gantt chart, which only reads, `--apply` writes worklogs to Jira. The dry run only reads,
so a read-only token is enough to try it. To write, you need:

- An API token that may write. A token with scopes needs `write:jira-work` besides the read scopes
  listed in [the token setup instructions](getting-started.md#rights-of-the-api-token). A token
  without scopes has all the permissions of your account, as does a personal access token on
  Jira Data Center.
- In the Jira project, the permissions to log work (**Work on issues**) and to edit and delete your
  own worklogs (**Edit Own Worklogs**, **Delete Own Worklogs**). The script changes and deletes only
  worklogs that it wrote itself, so it does not need the right to change the worklogs of others.

Every worklog gets the Jira account that the script logs in with as its author; the comment names
the person who booked the hours in Qics.

To keep the read-only token in `.env` for the Gantt chart, give the write token only to the import.
A variable that is set in the shell wins over `.env`:

```
JIRA_API_TOKEN=<write token> python3 import_hours.py Production-2026-12-04.xlsx --apply
```

## hours.toml

Copy `hours.example.toml` to `hours.toml` and adjust it.

```toml
start_date = "2026-09-07"

[budgets]
"Customer sign-up" = "SHOP-1"
"Shopping cart" = "SHOP-2"
```

- `[budgets]` maps the name of a Qics budget to an epic key. Rows of a budget that is not listed,
  such as `Project management`, are skipped and shown in the report. Each epic key must look
  like an issue key, such as `SHOP-12`; a lowercase key is accepted.
- `start_date` is the cut-off date. Rows dated before it are never imported. The default is
  `2026-11-02`: hours before that date were registered in Jira in another way, and importing them
  would count them twice.

## Dry run and --apply

Without `--apply` the script only reads from Jira. It prints, per epic, how many worklogs it would
create, update, move to another epic, leave alone, or find missing in the export, the hours per ISO
week (`W46-2026: 72 h`), and the hours it skipped and why.

With `--apply` it writes the changes. Worklogs are created and updated with the remaining estimate
left alone (`adjustEstimate=leave`). If Jira refuses a change, the script stops and keeps any
changes already applied. Rerun the script after resolving the error.

## The Qics #ID marker

Every worklog the script writes ends its comment with `Qics #<ID>`, such as
`Jan: Work (Dev) — Qics #373742`. This marker is how a later run finds its own worklogs again, so
running the script twice does not create duplicates. Only a marker at the very end of the comment
counts. Worklogs without the marker are never changed or deleted. On Jira Cloud the comment is
rich text, and on Jira Data Center it is plain text. The marker works the same on both.

The script looks for the marker on the epics in `[budgets]` and on every issue that Jira finds with
`worklogComment ~ "Qics"` in the projects of those epics, so it also finds the worklogs on an epic
that a budget no longer maps to. Worklogs in other projects are left alone: when a budget moves to an
epic in another project, delete the old worklogs by hand, or they count twice.

A row that changed in Qics (hours, date, text) updates its worklog. A row whose budget now maps to
another epic is deleted from the old epic and created on the new one.

When two worklogs carry the same Qics ID, the report lists them as
`duplicate Qics #ID on KEY and KEY`. One copy is kept (the one on the epic the row maps to, if there
is one) and the other copies are treated as missing.

## --delete-missing

A worklog that has the marker but whose Qics ID is not in the export is reported as missing, with
its hours. Only worklogs dated within the first and last date of the imported rows count, so an
export of one period does not remove the other periods. This also means that a row deleted in Qics
whose date lies outside the first–last date of the export is not reported as missing.

Missing worklogs are kept, and still count in Jira, unless you run with `--apply --delete-missing`,
which deletes them. `--delete-missing` without `--apply` stops with an error.
