import argparse
import os

from atowm_remote.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve one SSH workspace request on stdin.")
    parser.add_argument("--shell-path", help="start a login shell in a hex-encoded directory")
    args = parser.parse_args()
    if args.shell_path is None:
        return serve()
    try:
        os.chdir(bytes.fromhex(args.shell_path).decode())
        os.environ["PWD"] = os.getcwd()
        shell = os.environ["SHELL"]
        os.execl(shell, shell, "-l")
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
