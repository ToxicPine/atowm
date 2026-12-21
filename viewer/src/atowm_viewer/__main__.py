import argparse
from dataclasses import replace

from atowm_viewer import Target
from atowm_viewer.terminal import run


def terminal() -> None:
    parser = argparse.ArgumentParser(description="Open an SSH workspace terminal.")
    parser.add_argument("uri")
    parser.add_argument(
        "--reports", action="store_true", help="Use a POSIX shell even without a project path"
    )
    parser.add_argument("--cwd", help="absolute remote working directory")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- remote executable [arguments...]")
    args = parser.parse_args()
    target = Target.parse(args.uri)
    if args.cwd:
        if not args.cwd.startswith("/") or not args.cwd.isprintable():
            parser.error("Invalid remote directory")
        target = replace(target, path=args.cwd)
    run(target, project_shell=bool(target.path or args.reports or args.command), program=tuple(args.command))


def main() -> None:
    parser = argparse.ArgumentParser(description="View or start a remote desktop application.")
    parser.add_argument("uri")
    parser.add_argument("session")
    parser.add_argument("name")
    parser.add_argument("desktop", nargs="?")
    args = parser.parse_args()

    from atowm_viewer.viewer import view

    view(args.uri, args.session, args.name, args.desktop)


if __name__ == "__main__":
    main()
