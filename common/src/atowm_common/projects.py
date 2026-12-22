"""Project directory checks shared by the desktop and the remote host."""

import os
import stat
from enum import IntEnum
from pathlib import Path


class DirectoryIssue(IntEnum):
    """The portable SSH directory check also returns these as shell exit codes."""

    MISSING = 43
    NOT_DIRECTORY = 44
    DENIED = 45
    UNAVAILABLE = 46


class DirectoryError(ValueError):
    def __init__(self, issue: DirectoryIssue, path: str | Path) -> None:
        self.issue = issue
        self.summary = {
            DirectoryIssue.MISSING: "Directory not found",
            DirectoryIssue.NOT_DIRECTORY: "Path is not a directory",
            DirectoryIssue.DENIED: "Directory access denied",
            DirectoryIssue.UNAVAILABLE: "Cannot enter directory",
        }[issue]
        super().__init__(f"{self.summary} · {path}")


def check_directory(folder: Path) -> None:
    # is_dir() cannot distinguish a missing path from a non-searchable parent.
    try:
        mode = folder.stat().st_mode
    except FileNotFoundError:
        raise DirectoryError(DirectoryIssue.MISSING, folder) from None
    except NotADirectoryError:
        raise DirectoryError(DirectoryIssue.NOT_DIRECTORY, folder) from None
    except PermissionError:
        raise DirectoryError(DirectoryIssue.DENIED, folder) from None
    if not stat.S_ISDIR(mode):
        raise DirectoryError(DirectoryIssue.NOT_DIRECTORY, folder)
    if not os.access(folder, os.X_OK):
        raise DirectoryError(DirectoryIssue.DENIED, folder)
