"""Replace the launcher process so the selected app keeps its workspace grant."""

import os
import shlex
import subprocess
import sys


def executables() -> list[str]:
    names: set[str] = set()
    for path in dict.fromkeys(os.get_exec_path()):
        try:
            with os.scandir(path) as entries:
                for item in entries:
                    if "\n" not in item.name and item.is_file() and os.access(item.path, os.X_OK):
                        names.add(item.name)
        except OSError:
            continue
    return sorted(names)


def main() -> None:
    menu = subprocess.run(
        ["wmenu", "-i", "-p", "Apps", "-N", "1D1117", "-S", "811729", "-m", "98EFF5"],
        input=os.fsencode("\n".join(executables()) + "\n"),
        stdout=subprocess.PIPE,
    )
    if menu.returncode:
        return
    try:
        argv = shlex.split(os.fsdecode(menu.stdout))
        if argv:
            os.execvp(argv[0], argv)
    except (OSError, ValueError) as error:
        sys.exit(f"atowm: {error}")


if __name__ == "__main__":
    main()
