from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

from .backup import run_backup
from .errors import EXIT_OK, EXIT_PROBLEM, EXIT_USAGE, ToolError, UsageError
from .restore import run_restore
from .s3io import S3Store, parse_location
from .verify import run_verify

ClientFactory = Callable[[], Any]
Sleeper = Callable[[float], None] | None
Clock = Callable[[], datetime]


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        raise UsageError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="s3-backup-verify",
        description="Back up a directory to an S3 prefix and verify every object.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    backup = commands.add_parser("backup", help="upload new and changed files, then the manifest")
    backup.add_argument("src", help="directory to back up")
    backup.add_argument("target", help="s3://bucket/prefix")
    backup.add_argument("--json", action="store_true", help="print the report as JSON")

    verify = commands.add_parser("verify", help="check every object against the manifest")
    verify.add_argument(
        "paths",
        nargs="+",
        metavar="PATH",
        help="an optional local source directory followed by s3://bucket/prefix",
    )
    verify.add_argument("--json", action="store_true", help="print the report as JSON")

    restore = commands.add_parser("restore", help="download and check every file in the manifest")
    restore.add_argument("target", help="s3://bucket/prefix")
    restore.add_argument("dest", help="directory to restore into")
    restore.add_argument("--dry-run", action="store_true", help="list what would be written")
    restore.add_argument("--force", action="store_true", help="overwrite existing files")
    restore.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser


def _emit(report: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        for line in report.lines():
            print(line)


def _store(make_client: ClientFactory, target: str, sleep: Sleeper) -> S3Store:
    return S3Store(make_client(), parse_location(target), sleep=sleep)


def _backup(args: argparse.Namespace, make_client: ClientFactory, sleep: Sleeper, now: Clock) -> int:
    parse_location(args.target)
    store = _store(make_client, args.target, sleep)
    _emit(run_backup(Path(args.src), store, now), args.json)
    return EXIT_OK


def _verify(args: argparse.Namespace, make_client: ClientFactory, sleep: Sleeper, now: Clock) -> int:
    if len(args.paths) > 2:
        raise UsageError("verify takes an optional source directory and one s3://bucket/prefix")
    *sources, target = args.paths
    parse_location(target)
    store = _store(make_client, target, sleep)
    report = run_verify(store, Path(sources[0]) if sources else None)
    _emit(report, args.json)
    return EXIT_OK if report.ok else EXIT_PROBLEM


def _restore(args: argparse.Namespace, make_client: ClientFactory, sleep: Sleeper, now: Clock) -> int:
    parse_location(args.target)
    store = _store(make_client, args.target, sleep)
    report = run_restore(store, Path(args.dest), dry_run=args.dry_run, force=args.force)
    _emit(report, args.json)
    return EXIT_OK if report.ok else EXIT_PROBLEM


_COMMANDS = {"backup": _backup, "verify": _verify, "restore": _restore}


def _default_client() -> Any:
    return boto3.client("s3")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def main(
    argv: list[str] | None = None,
    *,
    client_factory: ClientFactory | None = None,
    sleep: Sleeper = None,
    now: Clock | None = None,
) -> int:
    make_client = client_factory or _default_client
    clock = now or _utc_now
    try:
        args = _build_parser().parse_args(argv)
        return _COMMANDS[args.command](args, make_client, sleep, clock)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return EXIT_OK if exc.code is None else EXIT_USAGE
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
