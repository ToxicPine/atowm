# atowmctl

Claim control and report activity from a terminal or agent in an atowm workspace. The tool uses Python’s standard library and the inherited `ATOWM_SOCKET` and `ATOWM_TOKEN`. It targets the launching workspace even when focus moves.

The first terminal in a workspace already holds the lock. Close it or run `atowmctl unlock` there to release it. Run `atowmctl lock` in another terminal to take over. Closing the owning terminal automatically releases the lock, even if the shell has no exit trap.

```sh
atowmctl title "Review sidebar"
atowmctl working
if make test; then
  atowmctl complete
else
  atowmctl failed
  atowmctl attention "Tests failed"
fi
```

- `working` starts the timer. Repeating it preserves the start time.
- `idle` clears the timer and result. Use `complete`, `failed` or `stopped` to record an outcome.
- `attention [MESSAGE]` asks for input. `ack` clears the request.

Commands stay quiet on success. Errors return a nonzero exit code and one JSON line on stderr, such as `{"error":"Another application controls this workspace"}`. Only the controller can report. Keep the token out of arguments and logs.

## Python

```python
from atowm_tools import ack, attention, status, title

title("Review sidebar")
status("working")
attention("Approve the patch?")
ack()
status("complete")
```

Reports return the resulting sidebar section. The `lock()` and `unlock()` functions return `None`. Invalid reports and broker rejections raise `ValueError`. Socket failures raise `OSError`.

## Build and test

This directory is a standalone uv2nix flake. Run `nix build` for `result/bin/atowmctl`, or `nix flake check` to run ty, Ruff and the tests. To develop locally, run `nix develop` and `uv run --locked atowmctl --help`.
