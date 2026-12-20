# atowmctl

Report activity from a terminal or agent running in an atowm workspace. The tool uses Python’s standard library and the inherited `ATOWM_SOCKET` and `ATOWM_TOKEN`. It targets the launching workspace even when focus moves.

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

Commands stay quiet on success. Errors go to stderr and return a nonzero exit code. All apps launched by atowm can report, including those with only tile-level window access. Keep the token out of arguments and logs.

## Python

```python
from atowm_tools import ack, attention, status, title

title("Review sidebar")
status("working")
attention("Approve the patch?")
ack()
status("complete")
```

Each call returns the resulting sidebar section. Invalid reports and broker rejections raise `ValueError`. Socket failures raise `OSError`.

## Build and test

This directory is a standalone uv2nix flake. Run `nix build` for `result/bin/atowmctl`, or `nix flake check` to run ty, Ruff and the tests. To develop locally, run `nix develop` and `uv run --locked atowmctl --help`.
