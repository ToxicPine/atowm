import argparse
import json
import sys
from pathlib import Path

from atowm_tools.cli import add_reports
from atowm_tools.ipc import request

from atowm.scopes.desktop import WINDOW_OPERATIONS


def main() -> None:
    parser = argparse.ArgumentParser(prog="atowm", description="Control your task or a tile within it.")
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("session", help="start the shell inside Sway").add_argument("--config", type=Path)
    add_reports(sub.add_parser)
    sub.add_parser("tree")
    sub.add_parser("close", help="close all windows in this workspace and remove it")
    remember = sub.add_parser("remember", help="save a launch command in workspace history")
    remember.add_argument("--cwd", default=".", help="resume here (default: current directory)")
    remember.add_argument("--title", default="", help="suggest a workspace title")
    remember.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [arguments...]")
    for op in ("tab", "split"):
        p = sub.add_parser(op)
        p.add_argument("--tile", help="descendant tile ID (default: scope root)")
        if op == "split":
            p.add_argument("axis", choices=["horizontal", "vertical"])
        p.add_argument("command", nargs=argparse.REMAINDER)
    for op in ("display", "windows", "wm"):
        p = sub.add_parser(op)
        p.add_argument("--app", help="application ID from tree (default: own display)")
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
    result = request(vars(args))
    if result is not None:
        print(json.dumps(result, indent=2) if isinstance(result, dict) else result)


def cli() -> None:
    try:
        main()
    except (OSError, ValueError) as e:
        sys.exit(f"atowm: {e}")


if __name__ == "__main__":
    cli()
