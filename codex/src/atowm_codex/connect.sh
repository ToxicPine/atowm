#!/bin/sh
set -eu

# Only the proxy should read the WebSocket handshake or write to its stream.
IFS= read -r directory
codex app-server daemon start </dev/null >/dev/null
cd -P "${directory:-${HOME}}"
pwd -P
exec codex app-server proxy
