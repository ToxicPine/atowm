"""Check a directory on a POSIX SSH host without depending on atowm-remote."""

from atowm_common.projects import DirectoryIssue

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
