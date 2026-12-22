#!/bin/sh
set -eu

# Keep the project path and service credentials off the command line.
IFS= read -r directory
cd -P "${directory:-${HOME}}"
pwd -P
opencode service start </dev/null
opencode service get password </dev/null
# Only the SSH forward belongs to the window. The service outlives it.
exec cat >/dev/null
