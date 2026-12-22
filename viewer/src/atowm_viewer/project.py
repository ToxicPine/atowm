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


def check_project(target: Target, control: str) -> None:
    """Reject a known bad project. Offline and non-POSIX hosts are still usable."""
    if not target.path:
        return
    script = f"sh -c 'IFS= read -r dir || exit 1; echo atowm-check; {ENTER_DIRECTORY}'"
    try:
        result = subprocess.run(
            target.ssh_args(command=script, control=control),
            input=target.path.encode() + b"\n",
            capture_output=True,
            env=ssh_environment(),
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if result.stdout.strip() == b"atowm-check" and result.returncode in DirectoryIssue:
        raise DirectoryError(DirectoryIssue(result.returncode), f"{target.destination} · {target.path}")
