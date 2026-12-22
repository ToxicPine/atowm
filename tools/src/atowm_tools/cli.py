"""Small commands for shell and agent hooks."""

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from atowm_common.cli import Parser, fail
from atowm_common.protocol import OutcomeUnknown

from . import RUN_ACTIONS, Report, ack, attention, lock, refresh_apps, status, title, unlock
from .ipc import request

TEXT_HELP = "use -- before text that starts with a dash"


class Arguments(argparse.Namespace):
    op: Report | Literal["share", "lock", "unlock", "remember", "refresh-apps"]
    value: str


def add_reports(add: Callable[..., argparse.ArgumentParser]) -> None:
    remember = add("remember", help="save a launch command in workspace history")
    remember.add_argument("--cwd", help="resume directory on this machine (default: current folder)")
    remember.add_argument("--title", default="", help="suggest a workspace title")
    remember.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [arguments...]")
    add("refresh-apps", help="refresh this SSH workspace’s remote applications and icons")
    share = add("share", help="join shared reporting and publish this window’s current status")
    share.add_argument("state", choices=RUN_ACTIONS)
    share.add_argument("value", nargs="?", default="", metavar="ATTENTION", help=TEXT_HELP)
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
    try:
        args.cwd = str(Path(args.cwd or ".").expanduser().resolve())
    except RuntimeError as error:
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
            case "share":
                print(request(vars(args), timeout=3))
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
