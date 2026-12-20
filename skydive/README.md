# Waterfall for Skydive

`waterfall serve` runs the session provider used by the CLI and atowm. Open `waterfall-preferences` to sign in and manage permissions. See [shortcuts and commands](../docs/desktop.md#skydive) and the [RPC contract](schemas/control-v1.json).

From the repository root on Linux, run `nix build .#waterfall` to build and run the Rust and [offline CLI tests](tests/cli.py), or `nix develop .#waterfall` for Rust development.

## CLI contract

Session commands require a running provider. Success exits 0 with empty stderr and either a newline-terminated result or no output. Failures leave stdout empty and write one newline-terminated JSON object to stderr. Invalid arguments exit 2 and operational errors exit 1. Neither stream includes logs or terminal formatting.

### Session microphone

| Command | Successful stdout |
| --- | --- |
| `waterfall mic status` | `unmuted`, `muted` or `disabled` |
| `waterfall mic mute` | `muted`, even if already muted |
| `waterfall mic unmute` | `unmuted`, even if already unmuted |
| `waterfall mic toggle` or `waterfall mute` | `muted` or `unmuted` after one inversion |

These commands require `waterfall status` to report `sharing`. The provider serializes changes and reports the state it accepted. If a request times out, check the state before retrying a toggle.

`unmuted` allows Skydive to send microphone audio. System mute still applies. The commands never change system audio settings or preferences. A local mute also prevents an RPC controller from unmuting the microphone. A session started without microphone support reports `disabled` until you enable the microphone in preferences and reconnect.

```jsonl
{"error":"No active Skydive session"}
{"error":"Microphone disabled for this session. Enable it in preferences and reconnect."}
{"error":"Waterfall provider is not running"}
```

For reactive clients, watch the read-only `mic` string action on `org.gtk.Actions` at bus name `io.github.ToxicPine.Waterfall`, path `/io/github/ToxicPine/Waterfall`. With `Gio.DBusActionGroup`, read its initial state and subscribe to `action-state-changed::mic`. The action uses the three values above and `inactive` outside a live session. The CLI returns an error in that case.

### Other commands

| Command after `waterfall` | Result |
| --- | --- |
| `status` | One of `checking`, `signed-out`, `unavailable`, `blocked`, `idle`, `listening`, `connecting`, `sharing`, `stopping` |
| `start`, `stop`, `toggle` | Silent on acceptance. Check `status` for the outcome of connecting or stopping. |
| `force-stop` | Silent. Immediately cancels sharing and revokes RPC control, even when idle. |
| `command`, `preferences`, `recheck-auth` | Silent on acceptance. The prompt requires a live session under local control. |
| `--check-config PATH` | Silent on successful validation. |
| `--probe` | One JSON report with `sections` and `account`. A completed report can contain failed checks. |
| `--login` | One JSON object with `profile`, `account`, `source` and nullable `account_id`. Browser and device-code instructions go to the controlling terminal. Without one, only browser sign-in is available. |
| `serve` or no arguments | Runs in the foreground without output. Provider logs go to the system journal. |
| `rpc` | A [JSON-RPC stream](schemas/control-v1.json). Individual requests receive protocol errors in the stream. Startup and transport failures use the CLI error format. |
| `--help`, `--version` | Plain text on stdout. |

Adapted from [Waterfall 0.2.2](https://github.com/ToxicPine/waterfall/tree/4742a1f487aaf13d22209cf1fc1e3d353e497e3f) under the [MIT license](LICENSE). The patched [WebRTC SCTP library](vendor/webrtc-sctp) retains its upstream licenses.
