"""Small, silent-on-success commands for shell and agent hooks."""

import argparse
import json
import sys
from collections.abc import Callable
from typing import Literal, Never

from atowm_common.protocol import OutcomeUnknown

from . import RUN_ACTIONS, Report, ack, attention, lock, status, title, unlock

TEXT_HELP = "use -- before text that starts with a dash"


def fail(message: str, code: int = 1, *, outcome: str | None = None) -> Never:
    reply = {"error": message}
    if outcome:
        reply["outcome"] = outcome
    print(json.dumps(reply), file=sys.stderr)
    raise SystemExit(code)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        fail(message, 2)


class Arguments(argparse.Namespace):
    op: Report | Literal["lock", "unlock"]
    value: str


def add_reports(add: Callable[[str], argparse.ArgumentParser]) -> None:
    add("lock")
    add("unlock")
    add("title").add_argument("value", metavar="TITLE", help=TEXT_HELP)
    for state in RUN_ACTIONS:
        add(state)
    add("attention").add_argument("value", nargs="?", default="", metavar="MESSAGE", help=TEXT_HELP)
    add("ack")


def main() -> None:
    parser = Parser(description="Claim a workspace controller lock and report task activity.")
    add_reports(parser.add_subparsers(dest="op", required=True).add_parser)
    args = parser.parse_args(namespace=Arguments())
    try:
        match args.op:
            case "lock":
                lock()
            case "unlock":
                unlock()
            case "title":
                title(args.value)
            case "attention":
                attention(args.value)
            case "ack":
                ack()
            case state:
                status(state)
    except OutcomeUnknown as exc:
        fail(str(exc), outcome="unknown")
    except (OSError, ValueError) as exc:
        fail(str(exc))
