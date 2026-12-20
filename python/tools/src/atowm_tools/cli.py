"""Small, silent-on-success commands for shell and agent hooks."""

import argparse
import sys
from collections.abc import Callable

from . import RUN_ACTIONS, Report, ack, attention, status, title


class Arguments(argparse.Namespace):
    op: Report
    value: str


def add_reports(add: Callable[[str], argparse.ArgumentParser]) -> None:
    add("title").add_argument("value", metavar="TITLE")
    for state in RUN_ACTIONS:
        add(state)
    add("attention").add_argument("value", nargs="?", default="", metavar="MESSAGE")
    add("ack")


def main() -> None:
    parser = argparse.ArgumentParser(description="Report activity to the current atowm workspace.")
    add_reports(parser.add_subparsers(dest="op", required=True).add_parser)
    args = parser.parse_args(namespace=Arguments())
    try:
        match args.op:
            case "title":
                title(args.value)
            case "attention":
                attention(args.value)
            case "ack":
                ack()
            case state:
                status(state)
    except (OSError, ValueError) as exc:
        sys.exit(f"atowmctl: {exc}")
