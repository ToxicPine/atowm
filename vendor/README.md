## Waterfall

The source in `waterfall/` comes from [ToxicPine/waterfall 0.2.2](https://github.com/ToxicPine/waterfall/tree/4742a1f487aaf13d22209cf1fc1e3d353e497e3f) under its [MIT license](waterfall/LICENSE). It includes upstream’s patched WebRTC SCTP library and its licenses.

The local version runs one session provider. Its GTK preferences include sign-in. The CLI and atowm share the provider’s GActions, while `waterfall rpc` retains the [upstream permission model](https://github.com/ToxicPine/waterfall/blob/4742a1f487aaf13d22209cf1fc1e3d353e497e3f/docs/control.md). The status action exposes the session phase and whether an RPC client is attached.

The floating control bar, tray, GNOME extension installer, updater and AppImage build are omitted. Cargo.lock pins kstring 2.0.2 for the Rust compiler in this flake. Build and run the offline package tests with `nix build .#waterfall` on Linux. For Rust development, run `nix develop .#waterfall` and change to `vendor/waterfall`.
