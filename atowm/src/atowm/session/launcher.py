"""Replace the launcher process so the selected app keeps its workspace grant."""

import os
import shlex
import subprocess
import sys

from atowm_common.colors import ui_colors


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
    colors = ui_colors()
    menu = subprocess.run(
        [
            "wmenu",
            "-i",
            "-p",
            "Apps",
            "-N",
            colors["surface"][1:],
            "-S",
            colors["selection"][1:],
            "-m",
            colors["focus"][1:],
        ],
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
