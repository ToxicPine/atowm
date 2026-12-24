"""The `atowm` command: the workspace reports of `atowmctl`, and control of the desktop’s windows."""

import argparse
import json
import os

from atowm_common.cli import Parser, fail
from atowm_common.protocol import NotPlaced, OutcomeUnknown

from .cli import TEXT_HELP, add_reports, prepare_remember
from .ipc import request

WINDOW_OPERATIONS = (
    "focus",
    "kill",
    "fullscreen toggle",
    "floating toggle",
    "move left",
    "move right",
    "move up",
    "move down",
    "split h",
    "split v",
    "layout tabbed",
    "layout toggle split",
)
POSITIONS = ("left", "right", "above", "below", "tab")
BUTTONS = ("left", "middle", "right")
DIRECTIONS = ("up", "down", "left", "right")
CLOSE_ACTIONS = ("begin", "status", "finish", "cancel")
# The desktop answers within this time, so a reply can't be mistaken for a lost one.
MAX_CLOSE_WAIT = 20


def prepare_close(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Leave out what was not asked for, and reject options that belong to another step."""
    if args.action is None:
        del args.action
    action = getattr(args, "action", None)
    if (wait := getattr(args, "wait", None)) is not None:
        if action != "status":
            parser.error("--wait requires close status")
        if not 1 <= wait <= MAX_CLOSE_WAIT:
            parser.error(f"--wait takes 1–{MAX_CLOSE_WAIT} seconds")
    if hasattr(args, "force") and action not in (None, "finish"):
        parser.error("--force requires close or close finish")


def main() -> None:
    parser = Parser(prog="atowm", description="Control your workspace and its windows.")
    sub = parser.add_subparsers(dest="op", required=True)
    add_reports(sub.add_parser)
    sub.add_parser("status", help="show this workspace's title and live state as JSON")
    sub.add_parser("tree")
    close = sub.add_parser("close", help="close this workspace or coordinate its shutdown")
    close.add_argument(
        "action",
        nargs="?",
        choices=CLOSE_ACTIONS,
        help="begin closes peers, finish waits for your terminal to exit",
    )
    close.add_argument(
        "--wait",
        type=int,
        metavar="SECONDS",
        default=argparse.SUPPRESS,
        help=f"wait for a status change (1–{MAX_CLOSE_WAIT} seconds)",
    )
    close.add_argument(
        "--force",
        action="store_true",
        default=argparse.SUPPRESS,
        help="disconnect remaining local clients on finish (unsaved work may be lost)",
    )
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
    # REMAINDER keeps the separator only when it is the first positional.
    # For split, argparse already consumes it after the axis.
    if args.op == "tab" and args.command[:1] == ["--"]:
        args.command.pop(0)
    if args.op == "remember":
        prepare_remember(args)
    if args.op == "close":
        prepare_close(args, parser)
    result = request(vars(args))
    if args.op == "status" or getattr(args, "action", None) == "status":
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
