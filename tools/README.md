# atowmctl

The first terminal in a workspace holds the controller lock. To take over, close that terminal or run `atowmctl unlock` there, then run `atowmctl lock` in another terminal in the same workspace.

```sh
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

Success is silent. Failure exits nonzero with one JSON error on stderr. The inherited `ATOWM_SOCKET` and `ATOWM_TOKEN` identify the workspace even after focus moves. Keep the token out of logs.

Run `nix build ./tools` from the repository root for `result/bin/atowmctl`. See the [Python API](src/atowm_tools/__init__.py) and [controller guide](../docs/controllers.md) for integration examples.
