import argparse
import base64
import json
import sys
from pathlib import Path
from typing import cast

from atowm.model import RUN_ACTIONS
from atowm.scopes.control import request
from atowm.scopes.desktop import WINDOW_OPERATIONS
from atowm.scopes.protocol import Request


def main() -> None:
    parser = argparse.ArgumentParser(prog="atowm", description="Control your task or a tile within it.")
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("session", help="start the shell inside Sway").add_argument("--config", type=Path)
    for op in (*RUN_ACTIONS, "ack", "tree"):
        sub.add_parser(op)
    sub.add_parser("close", help="close all windows in this workspace and remove it")
    remember = sub.add_parser("remember", help="save a launch command in workspace history")
    remember.add_argument("--cwd", default=".", help="resume here (default: current directory)")
    remember.add_argument("--title", default="", help="suggest a workspace title")
    remember.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [arguments...]")
    sub.add_parser("title").add_argument("value")
    sub.add_parser("attention").add_argument("value", nargs="?", default="")
    for op in ("tab", "split"):
        p = sub.add_parser(op)
        p.add_argument("--tile", help="descendant tile ID (default: scope root)")
        if op == "split":
            p.add_argument("axis", choices=["horizontal", "vertical"])
        p.add_argument("command", nargs=argparse.REMAINDER)
    for op in ("capture", "windows", "type", "key", "click", "wm"):
        p = sub.add_parser(op)
        p.add_argument("--app", help="application ID from tree (default: own display)")
        if op == "capture":
            p.add_argument("output", nargs="?", default="-")
        if op == "type":
            p.add_argument("text")
        if op == "key":
            p.add_argument(
                "--mod", action="append", default=[], choices=["ctrl", "alt", "shift", "logo"]
            )
            p.add_argument("key")
        if op == "click":
            p.add_argument("x", type=int)
            p.add_argument("y", type=int)
            p.add_argument("--button", type=int, choices=[1, 2, 3], default=1)
        if op == "wm":
            p.add_argument("window", type=int)
            p.add_argument("action", choices=WINDOW_OPERATIONS)
    args = parser.parse_args()
    if args.op == "session":
        from atowm.session.shell import run

        return run(args.config)
    if getattr(args, "command", [])[:1] == ["--"]:
        args.command.pop(0)
    if args.op == "remember":
        args.cwd = str(Path(args.cwd).expanduser().resolve())
    result = request(cast(Request, vars(args)))
    if args.op == "capture":
        if not isinstance(result, str):
            raise ValueError("Invalid capture response")
        data = base64.b64decode(result)
        if args.output == "-":
            sys.stdout.buffer.write(data)
        else:
            Path(args.output).write_bytes(data)
    elif result is not None:
        print(json.dumps(result, indent=2) if isinstance(result, dict) else result)


def cli() -> None:
    try:
        main()
    except (OSError, ValueError) as e:
        sys.exit(f"atowm: {e}")


if __name__ == "__main__":
    cli()
