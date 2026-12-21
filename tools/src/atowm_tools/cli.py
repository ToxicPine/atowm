"""Small, silent-on-success commands for shell and agent hooks."""

import argparse
import os
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from atowm_common.cli import Parser, fail
from atowm_common.protocol import OutcomeUnknown

from . import RUN_ACTIONS, Report, ack, attention, lock, refresh_apps, status, title, unlock
from .ipc import request

TEXT_HELP = "use -- before text that starts with a dash"


class Arguments(argparse.Namespace):
    op: Report | Literal["lock", "unlock", "remember", "refresh-apps"]
    value: str


def add_reports(add: Callable[..., argparse.ArgumentParser]) -> None:
    remember = add("remember", help="save a launch command in workspace history")
    remember.add_argument(
        "--cwd", help="resume directory (current folder, or remote project for local SSH frontends)"
    )
    remember.add_argument(
        "--frontend",
        action="store_true",
        default=argparse.SUPPRESS,
        help="resume a local application in this SSH workspace",
    )
    remember.add_argument("--title", default="", help="suggest a workspace title")
    remember.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [arguments...]")
    add("refresh-apps", help="refresh this SSH workspace’s remote applications and icons")
    add("lock")
    add("unlock")
    add("title").add_argument("value", metavar="TITLE", help=TEXT_HELP)
    for state in RUN_ACTIONS:
        add(state)
    add("attention").add_argument("value", nargs="?", default="", metavar="MESSAGE", help=TEXT_HELP)
    add("ack")


def prepare_remember(args: argparse.Namespace) -> None:
    if args.command[:1] == ["--"]:
        args.command.pop(0)
    if "ATOWM_REMOTE_PATH" in os.environ and os.getenv("ATOWM_TOKEN") != "remote":
        # A local SSH frontend cannot resolve a path on the other computer.
        if args.cwd is None:
            del args.cwd
    else:
        try:
            args.cwd = str(Path(args.cwd or ".").expanduser().resolve())
        except RuntimeError as error:
            # expanduser() cannot resolve a nonexistent account.
            raise ValueError(str(error)) from error


def main() -> None:
    parser = Parser(description="Claim a workspace controller lock and report task activity.")
    add_reports(parser.add_subparsers(dest="op", required=True).add_parser)
    args = parser.parse_args(namespace=Arguments())
    try:
        match args.op:
            case "remember":
                prepare_remember(args)
                request(vars(args), timeout=3)
            case "refresh-apps":
                refresh_apps()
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
