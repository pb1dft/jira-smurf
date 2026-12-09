# Installation and commands

## Requirements

- Python 3.9 or newer
- A Jira Cloud account and API token, or a Jira Data Center or Server account and personal access token

Install the dependencies and create local configuration files:

```bash
pip install -r requirements.txt
cp .env.example .env
cp gantt.example.toml gantt.toml
```

Both local files are ignored by Git. Keep your API token in `.env`, never in source control.

Instead of running `python jira_smurf.py` from this folder, you can install the tool with
`pip install .`. That gives the commands `jira-smurf` and `jira-smurf-import-hours`, which take the
same options. They read `.env` and `gantt.toml` in the folder you run them from.

To generate `gantt.toml` from Jira, fill in `.env` and run `python jira_smurf.py --generate-config`.
The command requires a new output file. See
[generate a configuration from Jira](configuration.md#generate-a-configuration-from-jira).

## Jira connection

Set these values in `.env`:

| Variable                  | Purpose                                                                                        |
| ------------------------- | ---------------------------------------------------------------------------------------------- |
| `JIRA_URL`                | Jira URL, such as `https://yourorg.atlassian.net` or `https://jira.example.com/jira`           |
| `JIRA_EMAIL`              | Atlassian account email (Jira Cloud only)                                                      |
| `JIRA_API_TOKEN`          | Token from [Atlassian API tokens](https://id.atlassian.com/manage-profile/security/api-tokens), or a Data Center personal access token |
| `JIRA_PROJECT`            | Project key, such as `SHOP`; a value that does not look like a key stops the run               |
| `JIRA_STORY_POINTS_FIELD` | Optional story-points field; defaults to `story_points`, then tries `customfield_10016`        |
| `JIRA_SPRINT_FIELD`       | Optional sprint field; defaults to `customfield_10020`                                         |
| `JIRA_DEPLOYMENT`         | Optional: `cloud` or `datacenter`. Without it, the tool detects which one `JIRA_URL` is       |
| `JIRA_USERNAME`           | Optional, Data Center only: log in with this username and its password in `JIRA_API_TOKEN`     |
| `JIRA_EPIC_LINK_FIELD`    | Optional Epic Link field; defaults to `customfield_10014` on Cloud and is looked up on Data Center |
| `SERVE_HOST`              | Optional address for `serve` to listen on; defaults to `127.0.0.1`, this computer only         |
| `SERVE_ALLOWED_HOSTS`     | Optional names the chart of `serve` may be opened by, such as that of a reverse proxy          |

Use `python jira_smurf.py fields` to find the story-points field.

### Rights of the API token

This section is for Jira Cloud. For Data Center, see [Jira Data Center](#jira-data-center).

Use a read-only token for the Gantt chart. The separate Qics import needs write permissions when you
run it with `--apply`. See [write access for the Qics import](hours-import.md#write-access-to-jira).

To make a read-only token:

1. Open your Atlassian account settings and go to **Security** → **API tokens** → **Create and
   manage API tokens**, or open
   [Atlassian API tokens](https://id.atlassian.com/manage-profile/security/api-tokens) directly.
2. Choose **Create API token with scopes**, give it a name and an expiry date, and pick the app
   **Jira**.
3. Show the **Classic** scopes and select all the read-only ones, such as `read:jira-work` and
   `read:jira-user`. Select no scope that starts with `write:` or `manage:`.
4. Copy the token into `JIRA_API_TOKEN` in `.env`. Atlassian shows it only once.

Atlassian explains these steps in
[Manage API tokens for your Atlassian account](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/),
and lists what each scope allows in
[Jira scopes](https://developer.atlassian.com/cloud/jira/platform/scopes-for-oauth-2-3LO-and-forge-apps/).

Jira accepts a token with scopes only through the Atlassian gateway, at
`https://api.atlassian.com/ex/jira/<cloud ID>`. If the Jira site rejects the token, the tool looks
up the site’s cloud ID and retries through the gateway. The links in the chart and the exports still
use `JIRA_URL`.

A token made with **Create API token**, without scopes, also works. It has all the rights of your
account, however, including the right to change issues.

## Jira Data Center

The tool also works with Jira Data Center and Jira Server (on-premise). Personal access tokens need
version 8.14 or newer. A site on `atlassian.net` or `jira.com` is Jira Cloud. For any other address
the tool asks Jira for its server info. Jira Cloud gives it without a login, so a site that asks for
a login is Data Center. When Jira cannot be reached, the tool stops and asks you to set
`JIRA_DEPLOYMENT`. Set `JIRA_DEPLOYMENT=datacenter` in `.env` to skip that question.

```bash
JIRA_URL=https://jira.example.com
JIRA_API_TOKEN=your-personal-access-token
JIRA_PROJECT=SHOP
JIRA_DEPLOYMENT=datacenter
```

- **Login.** Make a personal access token in Jira under your profile → **Personal Access Tokens**,
  and put it in `JIRA_API_TOKEN`. Leave `JIRA_EMAIL` empty. A personal access token has all the
  rights of your account. If your Jira does not allow these tokens, set `JIRA_USERNAME` and put your
  password in `JIRA_API_TOKEN`.
- **Fields.** Story points and sprints have other field IDs than on Jira Cloud. Run
  `python jira_smurf.py --generate-config new.toml` to find them, and set `JIRA_STORY_POINTS_FIELD`
  and `JIRA_SPRINT_FIELD` as it says. The command stops when the file already exists. The tool finds
  the Epic Link field itself. If it cannot, the run prints a warning; then set `JIRA_EPIC_LINK_FIELD`.
- **Epics.** Stories belong to their epic through the Epic Link field.
- **Velocity.** Data Center cannot search on the date a story was done. The tool takes the stories
  that are done now and changed status in the week. A story's done date is the day its status
  category changed when Jira gives it, or else its resolution date, or else the day of its last status
  change. A story with none of these is left out, with a warning.
- **https.** Use an `https://` address. With `http://`, your token or password goes over the network
  unencrypted, and the tool warns about it.
- **Certificates.** For a Jira server with a certificate from your own organization, set
  `REQUESTS_CA_BUNDLE` to the file with that certificate.

## Commands

```bash
# Write a first gantt.toml, or another file, from Jira
python jira_smurf.py --generate-config
python jira_smurf.py --generate-config other.toml

# Export stories
python jira_smurf.py csv
python jira_smurf.py csv -o stories.csv
python jira_smurf.py csv -c other.toml -o stories.csv
python jira_smurf.py html -o stories.html
python jira_smurf.py html -c other.toml -o stories.html

# Create or serve a chart
python jira_smurf.py gantt -o gantt.html
python jira_smurf.py gantt -c other.toml -o gantt.html
python jira_smurf.py serve --history plannings
python jira_smurf.py serve --port 8080 --no-open
python jira_smurf.py serve --history plannings --since

# Choose the components for one run, instead of the components in gantt.toml
python jira_smurf.py gantt -o gantt.html --component "Checkout"
python jira_smurf.py gantt -o gantt.html --component "Checkout" --component "Payments"
python jira_smurf.py gantt -o gantt.html --all

# Compare plans
python jira_smurf.py gantt -o gantt.html --history plannings --since
python jira_smurf.py gantt -o gantt.html --history plannings --since 2026-10-01

# Measure velocity
python jira_smurf.py velocity
python jira_smurf.py velocity --weeks 4
```

Run `python jira_smurf.py --help` or add `--help` after a command for all options. Progress is
written to standard error, so it does not end up in the exported output.

## Convenience script

On macOS, `./generate-gantt.sh` creates `plannings/gantt-YYYY-MM-DD.html`, stores plan history, and
opens the chart. It uses `.venv/bin/python` when available. Extra arguments are passed to `gantt`:

```bash
./generate-gantt.sh --since 2026-10-01
```

## Running the tests

The tests need no Jira. Run them with [uv](https://docs.astral.sh/uv/):

```bash
uv run --with-requirements requirements.txt python -m unittest
```

The tests and the demo do not read your `.env`, so your own settings cannot change their result.
One test runs the demo and compares its files with those in `demo/plannings/`. When a change
alters the chart or the exports, run `python3 demo/demo.py` and commit the new demo files.

The browser tests in `tests/test_chart_browser.py` open the demo chart in Chromium and check its
controls, and that text from Jira cannot run as script. They are skipped unless Playwright is there:

```bash
uv run --with-requirements requirements.txt --with playwright python -m unittest
```

They need a Chromium (`playwright install chromium`) or Chrome. The chart library is GPL-licensed, so
it is not in this repository: the first run downloads its two files to `~/.cache/jira-smurf-test`.

On GitHub, [`.github/workflows/tests.yml`](../.github/workflows/tests.yml) runs all tests, with the
browser tests, on every push and pull request.

### The code

`jira_smurf.py` is the command; the code is in the `smurf` package. Its modules are listed in
[`smurf/__init__.py`](../smurf/__init__.py), from the Jira connection in `jira_api` up to the command
line in `cli`. The chart page is [`smurf/templates/gantt.html`](../smurf/templates/gantt.html) with
its script in [`gantt.js`](../smurf/templates/gantt.js); the script reads its data from one `DATA`
object. In a test, patch a function in the module that defines it, such as
`mock.patch.object(js.defined_in("search_issues"), "search_issues")`. `jira_smurf` refuses a patch, so
a test cannot patch a copy that no code calls.

Next: [configure the plan](configuration.md).
