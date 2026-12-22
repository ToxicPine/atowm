{ sway-unwrapped, wlroots_0_20 }:
let
  sway = sway-unwrapped.override {
    wlroots_0_20 = wlroots_0_20.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [ ./popup-grab.patch ];
    });
  };
in (import ./upstream { sway-unwrapped = sway; }).overrideAttrs (old: {
  patches = (old.patches or [ ]) ++ [ ./titlebar.patch ./hold.patch ./commands.patch ./placement.patch ./controller.patch ];
  postPatch = (old.postPatch or "") + ''
    cp ${./close.c} sway/commands/atowm_close.c
    cp ${./controller.c} sway/commands/atowm_controller.c
    cp ${./controller.h} include/sway/controller.h
    cp ${./input.c} sway/commands/atowm_input.c
    cp ${./layout.c} sway/commands/atowm_layout.c
    cp ${./placement.c} sway/commands/atowm_placement.c
    cp ${./placement.h} include/sway/placement.h
  '';
})
