{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm;
  waterfall = pkgs.callPackage ./package.nix { };
  gtkTheme = pkgs.callPackage ../gtk4-theme/package.nix { selector = "window.command"; };
  theme = pkgs.runCommand "waterfall-gtk4.css" { } ''
    cat ${gtkTheme}/share/atowm/gtk4.css ${./theme.css} > "$out"
  '';
  shortcuts = import ./shortcuts.nix;
in {
  options.programs.atowm.waterfall.enable =
    lib.mkEnableOption "Waterfall Skydive sharing, status and shortcuts";

  config = lib.mkIf (cfg.enable && cfg.waterfall.enable) {
    programs.atowm.statusItems = [ "waterfall" ];
    environment.etc."xdg/waterfall/style.css".source = theme;
    environment.systemPackages = [ waterfall pkgs.adwaita-icon-theme ];
    programs.atowm.extraConfig = let
      toLua = lib.generators.toLua { multiline = false; };
      chord = lib.replaceStrings [ "Super" "Shift" "," "+" ] [ "SUPER" "SHIFT" "comma" " + " ];
      run = command: "hl.dsp.exec_cmd(${toLua "${waterfall}/bin/${command}"})";
    in lib.mkBefore ''
      hl.window_rule({ match = { class = "^io[.]github[.]ToxicPine[.]Waterfall$" }, float = true })
      hl.on("hyprland.start", function() hl.exec_cmd(${toLua "${waterfall}/bin/waterfall serve"}) end)
      ${lib.concatStringsSep "\n" (lib.mapAttrsToList (keys: spec:
        "hl.bind(${toLua (chord keys)}, ${run spec.command}, ${toLua { locked = spec.locked or false; }})"
      ) shortcuts)}
    '';
  };
}
