"""Check a directory on a POSIX SSH host without depending on atowm-remote."""

import subprocess

from atowm_common.projects import DirectoryError, DirectoryIssue

from atowm_viewer import Target, ssh_environment

# Only diagnose a failed cd. A parent without search permission can make every
# test on a child look like a missing file. Inspect the nearest visible ancestor.
ENTER_DIRECTORY = f"""
if ! cd "$dir" 2>/dev/null; then
    parent=$dir
    while [ ! -e "$parent" ] && [ "$parent" != / ]; do
        parent=${{parent%/*}}
        parent=${{parent:-/}}
    done
    [ -d "$parent" ] || exit {DirectoryIssue.NOT_DIRECTORY}
    [ -x "$parent" ] || exit {DirectoryIssue.DENIED}
    [ "$parent" = "$dir" ] || exit {DirectoryIssue.MISSING}
    exit {DirectoryIssue.UNAVAILABLE}
fi
"""


COMMAND_MISSING = 47


def check_project(target: Target, control: str, *, cwd: str = "", executable: str = "") -> None:
    """Reject known failures. Offline and non-POSIX hosts are still usable."""
    paths = list(dict.fromkeys(path for path in (target.path, cwd) if path))
    if not paths and not executable:
        return
    # One round trip even when a controller saved a subdirectory. Only trust
    # results from our script, never an SSH failure with a similar exit code.
    script = f"""
IFS= read -r exe || exit 1
echo atowm-check
while IFS= read -r dir; do
    printf "%s\\n" "$dir"
    {ENTER_DIRECTORY}
done
[ -z "$exe" ] || command -v -- "$exe" >/dev/null 2>&1 || exit {COMMAND_MISSING}
"""
    try:
        result = subprocess.run(
            target.ssh_args(command=f"sh -c '{script}'", control=control),
            input="".join(f"{value}\n" for value in [executable, *paths]).encode(),
            capture_output=True,
            env=ssh_environment(),
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    lines = result.stdout.splitlines()
    if not lines or lines[0] != b"atowm-check":
        return
    if result.returncode in DirectoryIssue:
        path = lines[-1].decode(errors="replace")
        if path in paths:
            raise DirectoryError(DirectoryIssue(result.returncode), f"{target.destination} · {path}")
    if result.returncode == COMMAND_MISSING and executable:
        raise ValueError(f"Command unavailable · {target.destination} · {executable}")
