{ sway-unwrapped }:
(import ./upstream { inherit sway-unwrapped; }).overrideAttrs (old: {
  patches = (old.patches or [ ]) ++ [ ./titlebar.patch ./hold.patch ];
  postPatch = (old.postPatch or "") + ''
    cp ${./input.c} sway/commands/atowm_input.c
    substituteInPlace sway/meson.build --replace-fail \
      "'commands/allow_tearing.c'," "'commands/allow_tearing.c', 'commands/atowm_input.c',"
    substituteInPlace include/sway/commands.h --replace-fail \
      'sway_cmd cmd_allow_tearing;' 'sway_cmd cmd_allow_tearing; sway_cmd cmd_atowm_input;'
    substituteInPlace sway/commands.c --replace-fail \
      '{ "border", cmd_border },' '{ "atowm_input", cmd_atowm_input }, { "border", cmd_border },'
  '';
})
