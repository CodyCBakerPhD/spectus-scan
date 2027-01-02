"""
The command line of the scan.

    conspectus validate-config config.json
    conspectus scan --config config.json --data-dir data-branch --cache-dir .spectus-cache
    conspectus keepalive --data-dir data-branch --cache-dir .spectus-cache
    conspectus bundle --data-dir data-branch --output-dir viewer-branch

A scan reads its token from the `GITHUB_TOKEN` environment variable, and a keepalive from `KEEPALIVE_TOKEN`. Run inside
GitHub Actions, the first three report problems as annotations, a scan and a keepalive write a summary to the job
summary, and a scan writes the number of records it appended to the `appended` step output.
"""

import argparse
import datetime
import os
import pathlib
import sys

from .bundle import write_bundle
from .cache import Cache
from .config import load_config, validate_config_text
from .github import GitHubClient
from .keepalive import KeepaliveStore, Keeper
from .keepalive import render_summary as render_keepalive_summary
from .scan import Scanner, render_summary
from .storage import DataStore


def _validate_config(arguments: argparse.Namespace, /) -> int:
    problems = validate_config_text(arguments.path.read_text(), check_format=not arguments.skip_format_check)
    for problem in problems:
        print(f"::error file={arguments.path}::{problem}")
    if not problems:
        print(f"{arguments.path} is valid")
    return 1 if problems else 0


def _write_github_file(variable: str, text: str, /) -> None:
    path = os.environ.get(variable)
    if path:
        with pathlib.Path(path).open("a") as file:
            file.write(text)


def _scan(arguments: argparse.Namespace, /) -> int:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("::error::Set GITHUB_TOKEN to a token that can read the repositories to scan")
        return 1

    config = load_config(arguments.config)
    cache = Cache(arguments.cache_dir)
    scanner = Scanner(
        client=GitHubClient(token=token, cache=cache),
        cache=cache,
        store=DataStore(arguments.data_dir),
        backfill=datetime.timedelta(days=arguments.backfill_days),
        force=arguments.force,
    )
    deadline = None
    if arguments.time_budget_minutes is not None:
        deadline = datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(minutes=arguments.time_budget_minutes)

    result = scanner.scan(config, deadline=deadline)
    for warning in result.warnings:
        print(f"::warning::{warning}")
    if result.stopped_early:
        print(f"::warning::Stopped early: {result.stopped_early}")

    summary = render_summary(result)
    print(summary)
    _write_github_file("GITHUB_STEP_SUMMARY", summary)
    _write_github_file("GITHUB_OUTPUT", f"appended={sum(result.appended.values())}\n")
    if result.failed:
        print(f"::error::{result.failed}")
        return 1
    return 0


def _keepalive(arguments: argparse.Namespace, /) -> int:
    token = os.environ.get("KEEPALIVE_TOKEN")
    if not token:
        print("::error::Set KEEPALIVE_TOKEN to a token that can change the workflows to keep alive")
        return 1

    cache = Cache(arguments.cache_dir)
    keeper = Keeper(
        client=GitHubClient(token=token, cache=cache),
        cache=cache,
        store=KeepaliveStore(arguments.data_dir),
        dry_run=arguments.dry_run,
    )
    result = keeper.run(regardless=arguments.now or arguments.dry_run)
    for warning in result.warnings:
        print(f"::warning::{warning}")
    summary = render_keepalive_summary(result, dry_run=arguments.dry_run)
    print(summary)
    if result.skipped is None:
        _write_github_file("GITHUB_STEP_SUMMARY", summary)
    if result.failed:
        print(f"::error::Schedules were not all kept alive: {result.failed}")
        return 1
    return 0


def _bundle(arguments: argparse.Namespace, /) -> int:
    now = datetime.datetime.now(tz=datetime.UTC)
    manifest = write_bundle(data_dir=arguments.data_dir, output_dir=arguments.output_dir, now=now)
    print(f"Bundled the records of {len(manifest['repositories'])} repositories")
    return 0


def main() -> None:
    """Run the command line."""
    parser = argparse.ArgumentParser(prog="conspectus", description=__doc__.split("\n\n")[0].strip())
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate-config", help="Check a config.json against the schema.")
    validate.add_argument("path", type=pathlib.Path)
    validate.add_argument(
        "--skip-format-check",
        action="store_true",
        help="Accept any formatting, not only pretty-printing with an indent of four spaces.",
    )

    scan = commands.add_parser("scan", help="Append the finished workflow runs of the configured repositories.")
    scan.add_argument("--config", type=pathlib.Path, required=True, help="The config.json to scan.")
    scan.add_argument("--data-dir", type=pathlib.Path, required=True, help="A checkout of the data branch.")
    scan.add_argument("--cache-dir", type=pathlib.Path, default=None, help="Where to keep the cache between scans.")
    scan.add_argument(
        "--backfill-days",
        type=float,
        default=90,
        help="How far back to look on the first scan of a repository (default: 90).",
    )
    scan.add_argument(
        "--time-budget-minutes",
        type=float,
        default=None,
        help="Stop starting new chunks of repositories after this long, keeping what was finished.",
    )
    scan.add_argument(
        "--force",
        action="store_true",
        help="List the newest runs of every repository, even those whose newest run looks unchanged.",
    )

    keepalive = commands.add_parser(
        "keepalive",
        help="Keep the schedules in every public repository that a token can push to from being turned off.",
    )
    keepalive.add_argument("--data-dir", type=pathlib.Path, required=True, help="A checkout of the data branch.")
    keepalive.add_argument(
        "--cache-dir",
        type=pathlib.Path,
        default=None,
        help="Where to keep the cache between scans.",
    )
    keepalive.add_argument("--now", action="store_true", help="Do it even if it has been done within the last week.")
    keepalive.add_argument("--dry-run", action="store_true", help="Say what would be done now, and change nothing.")

    bundle = commands.add_parser("bundle", help="Join the records into the few files that the web page reads.")
    bundle.add_argument("--data-dir", type=pathlib.Path, required=True, help="A checkout of the data branch.")
    bundle.add_argument(
        "--output-dir",
        type=pathlib.Path,
        required=True,
        help="Where to write them, in place of anything that is there.",
    )

    arguments = parser.parse_args()
    handlers = {"validate-config": _validate_config, "scan": _scan, "keepalive": _keepalive, "bundle": _bundle}
    sys.exit(handlers[arguments.command](arguments))


if __name__ == "__main__":
    main()
