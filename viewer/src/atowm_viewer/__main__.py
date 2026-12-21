import argparse
import subprocess

from atowm_viewer import Target
from atowm_viewer.client import ssh_environment


def terminal() -> None:
    parser = argparse.ArgumentParser(description="Open an SSH workspace terminal.")
    parser.add_argument("uri")
    target = Target.parse(parser.parse_args().uri)
    # Keep errors readable in Kitty. A plain login works even when the host
    # has no POSIX sh or the project directory has been moved.
    try:
        result = subprocess.run(target.terminal(), env=ssh_environment())
        if result.returncode and target.path and result.returncode != 255:
            input("Press Enter for a plain SSH login, or Ctrl+D to close. ")
            result = subprocess.run(target.ssh_args(terminal=True), env=ssh_environment())
        if result.returncode:
            input("SSH exited. Press Enter to close. ")
    except (EOFError, KeyboardInterrupt):
        pass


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
