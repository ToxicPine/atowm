{ sway-unwrapped }:
sway-unwrapped.overrideAttrs (old: {
  patches = (old.patches or [ ]) ++ [ ./split-focus.patch ./swap-focus.patch ];
})
