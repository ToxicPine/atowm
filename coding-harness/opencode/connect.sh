#!/bin/sh
set -eu

# Read data on stdin, outside the login shell's command line. The remaining
# pipe is the lifetime lease for this window's private server.
IFS= read -r directory
IFS= read -r client
IFS= read -r OPENCODE_PASSWORD
export OPENCODE_PASSWORD
cd -P "${directory:-${HOME}}"
# OpenCode tries the client's cwd before falling back to the server's cwd.
if [ -d "${client}" ] && [ "${client}" != "${PWD}" ]; then
    echo "OpenCode client directory also exists on the SSH host" >&2
    exit 1
fi
exec opencode serve --stdio --hostname 127.0.0.1 --port 0
