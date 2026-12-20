# Sway focus fixes

These patches apply independently to Sway 1.12 and [c7aa14e](https://github.com/swaywm/sway/commit/c7aa14ea3c1f62ab715a0ec9af8406f3e3a8e03b).

- Splitting an inactive workspace’s selected tab preserves its place in each seat’s focus stack.
- Swapping tiled siblings avoids transient focus changes. Swaps from an empty workspace keep it focused.

Run `nix build -L ".#checks.$(nix eval --impure --raw --expr builtins.currentSystem).sway-focus"` on Linux to test without atowm extensions. To compare another build, put its `sway` and `swaymsg` on `PATH` alongside Kitty and run `python3 check.py -v` here.
