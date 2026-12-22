import argparse
import json
import os
from pathlib import Path

from atowm_common.cli import Parser, fail
from atowm_common.protocol import NotPlaced, OutcomeUnknown
from atowm_tools.cli import TEXT_HELP, add_reports, prepare_remember
from atowm_tools.ipc import request

from atowm.scopes.protocol import BUTTONS, DIRECTIONS, POSITIONS, WINDOW_OPERATIONS


def on_remote() -> None:
    """Open a command in the SSH workspace's normal reconnecting terminal."""
    from atowm_viewer import Target

    from atowm.model import terminal_command

    parser = Parser(description=on_remote.__doc__)
    parser.add_argument("--cwd", default="", help="absolute remote working directory")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command[:1] == ["--"]:
        args.command.pop(0)
    if not args.command or not args.command[0]:
        parser.error("Provide a remote command")
    if args.cwd and (not args.cwd.startswith("/") or not args.cwd.isprintable()):
        parser.error("Invalid remote directory")
    try:
        target = Target.from_environment()
        if not target:
            raise ValueError("Expected an SSH workspace")
        argv = terminal_command(target.uri, args.cwd, args.command)
        os.execvp(argv[0], argv)
    except (OSError, ValueError) as error:
        fail(str(error))


def main() -> None:
    parser = Parser(prog="atowm", description="Control your workspace and its windows.")
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("session", help="start the shell inside Sway").add_argument("--config", type=Path)
    add_reports(sub.add_parser)
    sub.add_parser("status", help="show this workspace's title and live state as JSON")
    sub.add_parser("tree")
    sub.add_parser("close", help="close all windows in this workspace and remove it")
    tab = sub.add_parser("tab")
    split = sub.add_parser("split")
    for p in (tab, split):
        p.add_argument(
            "--anchor",
            type=int,
            default=argparse.SUPPRESS,
            help="open beside this native window without taking focus",
        )
        p.add_argument(
            "--fork",
            action="store_true",
            default=argparse.SUPPRESS,
            help="keep an anchored reservation after the launcher exits",
        )
        p.add_argument(
            "--wait-for-tiled",
            action="store_true",
            default=argparse.SUPPRESS,
            help="allow startup dialogs while waiting for the first tiled window",
        )
    split.add_argument("axis", choices=["horizontal", "vertical"])
    for p in (tab, split):
        p.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [arguments...]")
    swap = sub.add_parser("swap", help="exchange two native windows without taking focus")
    swap.add_argument("window", type=int)
    swap.add_argument("other", type=int)
    place = sub.add_parser("place", help="move a tiled window relative to another in this workspace")
    place.add_argument("window", type=int)
    place.add_argument("position", choices=POSITIONS)
    place.add_argument("anchor", type=int)
    resize = sub.add_parser("resize", help="set a tiled window's share of its parent split")
    resize.add_argument("window", type=int)
    resize.add_argument("percent", type=int, help="percentage from 1 to 99")
    sub.add_parser("windows", help="show the workspace tree with window IDs")
    wm = sub.add_parser("wm")
    wm.add_argument("window", type=int)
    wm.add_argument("action", choices=WINDOW_OPERATIONS)
    for op, help_text in (
        ("capture", "write a native window as PNG to stdout"),
        ("type", "type printable text into a background window"),
        ("key", "send XKB keys to a background window"),
        ("click", "click at window-local coordinates"),
        ("drag", "drag between two points on the same surface"),
        ("scroll", "scroll at a window-local point in wheel steps"),
    ):
        p = sub.add_parser(op, help=help_text)
        p.add_argument("window", type=int)
        if op == "type":
            p.add_argument("value", metavar="TEXT", help=TEXT_HELP)
        elif op == "key":
            p.add_argument("command", metavar="KEY", nargs="+")
        elif op in ("click", "drag", "scroll"):
            p.add_argument("x", type=int)
            p.add_argument("y", type=int)
            if op in ("click", "drag"):
                p.add_argument("--button", choices=BUTTONS, default="left")
            if op == "click":
                p.add_argument("--double", action="store_const", dest="count", const=2, default=1)
            elif op == "drag":
                p.add_argument("end_x", type=int)
                p.add_argument("end_y", type=int)
            else:
                p.add_argument("direction", choices=DIRECTIONS)
                p.add_argument("steps", type=int, nargs="?", default=1, help="wheel steps (1–100)")
    args = parser.parse_args()
    if args.op == "session":
        from atowm.session.shell import run

        return run(args.config)
    # REMAINDER keeps the separator only when it is the first positional.
    # For split, argparse already consumes it after the axis.
    if args.op == "tab" and args.command[:1] == ["--"]:
        args.command.pop(0)
    if args.op == "remember":
        prepare_remember(args)
    result = request(vars(args))
    if args.op == "status":
        if not isinstance(result, dict):
            raise ValueError("Expected a workspace status from atowm")
        print(json.dumps(result, separators=(",", ":")))
        return
    if args.op == "capture":
        if not isinstance(result, str) or not result:
            raise ValueError("Missing capture target")
        os.execlp("grim", "grim", "-T", result, "-")
    if result is not None:
        print(json.dumps(result, indent=2) if isinstance(result, dict) else result)


def cli() -> None:
    try:
        main()
    except OutcomeUnknown as e:
        fail(str(e), outcome="unknown")
    except NotPlaced as e:
        fail(str(e), outcome="not_placed")
    except (OSError, ValueError) as e:
        fail(str(e))


if __name__ == "__main__":
    cli()
