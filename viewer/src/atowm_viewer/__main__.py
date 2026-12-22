import argparse
from dataclasses import replace

from atowm_common.cli import Parser, fail
from atowm_common.protocol import DISPLAY_ID

from atowm_viewer import Target
from atowm_viewer.terminal import run


def destination(uri: str) -> Target:
    try:
        if uri == "@workspace":
            if target := Target.from_environment():
                return target
            raise ValueError("Expected an SSH workspace")
        return Target.parse(uri)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def terminal() -> None:
    parser = Parser(description="Open an SSH workspace terminal.")
    parser.add_argument("uri", type=destination)
    parser.add_argument(
        "--reports", action="store_true", help="Use a POSIX shell even without a project path"
    )
    parser.add_argument("--cwd", help="absolute remote working directory")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- remote executable [arguments...]")
    args = parser.parse_args()
    target = args.uri
    if args.cwd is not None:
        if not args.cwd.startswith("/") or not args.cwd.isprintable():
            parser.error("Invalid remote directory")
        target = replace(target, path=args.cwd)
    if args.command and not args.command[0]:
        parser.error("Provide an application command")
    try:
        run(
            target,
            project_shell=bool(target.path or args.reports or args.command),
            program=tuple(args.command),
        )
    except OSError as error:
        fail(str(error))


def main() -> None:
    parser = Parser(description="View or start a remote desktop application.")
    parser.add_argument("uri", type=destination)
    parser.add_argument("session")
    parser.add_argument("name")
    parser.add_argument("desktop", nargs="?")
    args = parser.parse_args()

    if not DISPLAY_ID.fullmatch(args.session):
        parser.error("Invalid display ID")

    from atowm_common.diagnostics import log_json

    from atowm_viewer.viewer import view

    log_json()
    view(args.uri, args.session, args.name, args.desktop)


if __name__ == "__main__":
    main()
