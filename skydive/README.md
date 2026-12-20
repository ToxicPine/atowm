# Waterfall for Skydive

`waterfall serve` runs the session provider used by the CLI and atowm. Open `waterfall-preferences` to sign in and manage permissions. See [shortcuts and commands](../docs/desktop.md#skydive) and the [RPC contract](schemas/control-v1.json).

From the repository root on Linux, run `nix build .#waterfall` to build and test, or `nix develop .#waterfall` for Rust development.

Adapted from [Waterfall 0.2.2](https://github.com/ToxicPine/waterfall/tree/4742a1f487aaf13d22209cf1fc1e3d353e497e3f) under the [MIT license](LICENSE). The patched [WebRTC SCTP library](vendor/webrtc-sctp) retains its upstream licenses.
