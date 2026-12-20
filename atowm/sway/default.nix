{ sway-unwrapped }:
(import ./upstream { inherit sway-unwrapped; }).overrideAttrs (old: {
  patches = (old.patches or [ ]) ++ [ ./titlebar.patch ./hold.patch ./commands.patch ./placement.patch ];
  postPatch = (old.postPatch or "") + ''
    cp ${./input.c} sway/commands/atowm_input.c
    cp ${./layout.c} sway/commands/atowm_layout.c
    cp ${./placement.c} sway/commands/atowm_placement.c
    cp ${./placement.h} include/sway/placement.h
  '';
})
