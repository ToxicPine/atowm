# atowmctl

Run `atowmctl lock` to claim control for your terminal. Close it or run `atowmctl unlock` to let another terminal take over.

```sh
atowmctl lock || exit 1
atowmctl title -- "Review sidebar"
atowmctl working
if make test; then
  atowmctl complete
else
  atowmctl failed
  atowmctl attention -- "Tests failed"
fi
```

Repeating `working` preserves the timer. Use `stopped` for an interrupted run, `idle` to clear the result and `ack` to clear an attention request.

For [shared reporting](../docs/controllers.md#share-progress-across-windows), run `atowmctl share working` or `atowmctl share working -- "Review?"` in each terminal. Run `atowmctl share complete` when that terminal finishes. Each report prints `owner` or `member` and replaces that terminal’s previous state and message.

Other commands are silent on success. Failure exits nonzero with one JSON error on stderr. The inherited `ATOWM_SOCKET` and `ATOWM_TOKEN` identify the workspace even after focus moves. Keep the token out of logs.

Run `nix build ./tools` from the repository root for `result/bin/atowmctl`. See the [Python API](src/atowm_tools/__init__.py) and [controller guide](../docs/controllers.md) for integration examples.
