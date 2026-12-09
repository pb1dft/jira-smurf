"""The command line: its options and main()."""

import argparse
import contextlib
import os
import sys
from datetime import date

from dotenv import find_dotenv, load_dotenv

from . import jira_api, configgen, commands, serve


def parse_since(value):
    """Return the --since value as a date, or "last" when it is "last"."""
    if value == "last":
        return value
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a date in the form YYYY-MM-DD")


def component_name(value):
    """Return a --component value without spaces around it; a blank one is an error."""
    if not value.strip():
        raise argparse.ArgumentTypeError("the component name is empty")
    return value.strip()


def add_component_options(parser):
    """Add --component and --all, which replace the components setting of the configuration file."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--component", metavar="NAME", action="append", type=component_name,
                       help="plan only stories with this Jira component instead of the components in the "
                            "configuration; repeat it for more components")
    group.add_argument("--all", action="store_true",
                       help="plan the stories of all components, ignoring the components in the configuration")


def chosen_components(args):
    """Return the components chosen on the command line: a list, [] for --all, or None to keep the configuration's."""
    if getattr(args, "all", False):
        return []
    return getattr(args, "component", None)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="jira_smurf.py",
        description="Export Jira Cloud or Data Center stories as CSV or HTML, or plan them in a Gantt chart.",
    )
    parser.add_argument("--generate-config", metavar="FILE", nargs="?", const="gantt.toml",
                        help="write a planning configuration with the team, statuses and open epics from Jira "
                             "to FILE (default: gantt.toml); an existing file is never overwritten")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    csv_parser = subparsers.add_parser("csv", help="export all stories of the project as CSV")
    csv_parser.add_argument("-o", "--output", metavar="FILE", help="write to FILE instead of standard output")
    csv_parser.add_argument("-c", "--config", metavar="FILE",
                            help="planning configuration with the columns in [columns] "
                                 "(default: gantt.toml, when it exists)")

    html_parser = subparsers.add_parser("html", help="export all stories of the project as an HTML table")
    html_parser.add_argument("-o", "--output", metavar="FILE", help="write to FILE instead of standard output")
    html_parser.add_argument("-c", "--config", metavar="FILE",
                             help="planning configuration with the columns in [columns] and the row colors "
                                  "in [status_colors] (default: gantt.toml, when it exists)")

    gantt_parser = subparsers.add_parser("gantt", help="schedule the configured stories and write a Gantt chart")
    gantt_parser.add_argument("-c", "--config", metavar="FILE", default="gantt.toml",
                              help="planning configuration (default: gantt.toml)")
    gantt_parser.add_argument("-o", "--output", metavar="FILE", help="write to FILE instead of standard output")
    gantt_parser.add_argument("--history", metavar="DIR",
                              help="store a snapshot of the plan in DIR, and show the changes and the trend "
                                   "from the snapshots there")
    gantt_parser.add_argument("--since", metavar="YYYY-MM-DD", nargs="?", const="last", type=parse_since,
                              help="compare with the latest snapshot on or before this date when the chart opens; "
                                   "without a date, with the latest snapshot before the current day")

    add_component_options(gantt_parser)

    serve_parser = subparsers.add_parser("serve", help="serve the Gantt chart, by default on localhost, with a button to refresh it from Jira")
    serve_parser.add_argument("-c", "--config", metavar="FILE", default="gantt.toml",
                              help="planning configuration (default: gantt.toml)")
    serve_parser.add_argument("--history", metavar="DIR",
                              help="on each refresh, store a snapshot of the plan and the chart in DIR, and show "
                                   "the changes and the trend from the snapshots there")
    serve_parser.add_argument("--since", metavar="YYYY-MM-DD", nargs="?", const="last", type=parse_since,
                              help="compare with the latest snapshot on or before this date when the chart opens; "
                                   "without a date, with the latest snapshot before the current day")
    add_component_options(serve_parser)
    serve_parser.add_argument("--host", metavar="ADDRESS", default=os.environ.get("SERVE_HOST", "").strip() or "127.0.0.1",
                              help="address to listen on, such as 0.0.0.0 for all network interfaces "
                                   "(default: SERVE_HOST in .env, or else 127.0.0.1)")
    serve_parser.add_argument("--allow-host", metavar="NAME", action="append", dest="allowed_hosts",
                              help="a name the chart may be opened by besides localhost, such as the name of "
                                   "a reverse proxy; repeat it for more names (default: SERVE_ALLOWED_HOSTS in .env)")
    serve_parser.add_argument("--port", metavar="N", type=int, default=8000, help="port to listen on (default: 8000)")
    serve_parser.add_argument("--no-open", action="store_true", help="do not open the chart in the browser")

    velocity_parser = subparsers.add_parser("velocity", help="measure the hours per story point of the last weeks")
    velocity_parser.add_argument("-c", "--config", metavar="FILE", default="gantt.toml",
                                 help="planning configuration with the team (default: gantt.toml)")
    velocity_parser.add_argument("--weeks", metavar="N", type=int, default=8,
                                 help="number of full weeks to look back, not counting the current week (default: 8)")

    subparsers.add_parser("fields", help="list the numeric fields of one story, to find the story points field")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.generate_config and args.command:
        parser.error("--generate-config cannot be combined with a command")
    if not args.generate_config and not args.command:
        parser.error("choose a command, or use --generate-config")
    if getattr(args, "since", None) and not args.history:
        parser.error("--since needs --history")
    if args.command == "velocity" and args.weeks < 1:
        parser.error("--weeks must be 1 or more")
    jira_api.validate_config()

    if args.generate_config:
        configgen.generate_config(args.generate_config)
        return
    if args.command == "fields":
        configgen.discover_fields()
        return
    if args.command == "velocity":
        commands.run_velocity(args.config, args.weeks)
        return
    if args.command == "serve":
        allowed_hosts = (serve.parse_host_names(" ".join(args.allowed_hosts)) if args.allowed_hosts
                         else serve.parse_host_names(os.environ.get("SERVE_ALLOWED_HOSTS", "")))
        serve.run_serve(args.config, args.history, args.since, args.port, not args.no_open, chosen_components(args),
                        args.host, allowed_hosts)
        return

    output = open(args.output, "w", encoding="utf-8", newline="") if args.output else sys.stdout
    try:
        with contextlib.redirect_stdout(output):
            if args.command == "gantt":
                commands.run_gantt(args.config, args.history, args.since, chosen_components(args))
            else:
                commands.run_export(args.command, getattr(args, "config", None))
    finally:
        if args.output:
            output.close()
    if args.output:
        print(f"Wrote {args.output}", file=sys.stderr)


def load_env_files():
    """Read .env in the current folder, then the one in the folder of the repository, without changing
    settings that are already set. An installed command has no repository folder, so it reads the
    current folder only."""
    load_dotenv(find_dotenv(usecwd=True))
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))


def run():
    """The jira-smurf command: read .env, then run main(). Importing the package never reads .env."""
    load_env_files()
    main()
