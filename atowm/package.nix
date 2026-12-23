{ lib, stdenv, callPackage, stdenvNoCC, makeWrapper, python3, gtk3, gtk-layer-shell
, gobject-introspection, sway-unwrapped, grim, pipewire, wireplumber, systemd, brightnessctl, ddcutil, gitMinimal, iw, util-linux
, kitty, adwaita-icon-theme, gsettings-desktop-schemas, wrapGAppsHook3
, openssh, wl-clipboard, foot
# Only macOS has these.
, atowm-mac ? null, wawona-app ? null
, pythonSet, codex, withTakeAction ? false }:
let
  bindings = import ./keybindings.nix { inherit lib; takeAction = withTakeAction; };
  python = pythonSet.override { inherit withTakeAction; };
  viewer = callPackage ../viewer/package.nix { inherit pythonSet; };
  onRemote = callPackage ./on-remote.nix { inherit viewer; };
  palette = callPackage ../common/palette.nix { };
  env = python.mkVirtualEnv "atowm-env" { atowm = lib.optional withTakeAction "take-action"; };
  unitTests = lib.fileset.toSource {
    root = ./tests;
    fileset = lib.fileset.difference ./tests (lib.fileset.unions [ ./tests/integration ./tests/keybindings.nix ]);
  };
  inherit (stdenv) isDarwin;
  desktopData = lib.makeSearchPath "share" ([ adwaita-icon-theme ] ++ lib.optional (!isDarwin) kitty);
  tools = [ sway-unwrapped grim gitMinimal openssh viewer wl-clipboard ]
    ++ (if isDarwin then [ foot atowm-mac wawona-app ]
      else [ pipewire wireplumber systemd brightnessctl ddcutil iw util-linux kitty ]);
in stdenvNoCC.mkDerivation {
  pname = "atowm";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 gitMinimal ];
  buildInputs = [ gtk3 gtk-layer-shell adwaita-icon-theme gsettings-desktop-schemas ];
  passthru = {
    inherit env desktopData withTakeAction;
    runtimeTools = tools;
    devEnv = python.mkVirtualEnv "atowm-dev" {
      atowm = [ ];
      atowm-remote = [ ];
      atowm-codex = [ ];
      atowm-harness = [ "opencode" ];
      pygobject-stubs = [ ];
    };
  };
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${unitTests} -v
  '';
  installPhase = ''
    mkdir -p $out/bin $out/share/atowm
    ln -s ${env}/${python3.sitePackages}/atowm/theme/art/*.png $out/share/atowm/
    ln -s ${onRemote}/bin/on-remote "''${out}/bin/on-remote"
    ln -s ${env}/bin/atowmctl $out/bin/atowmctl
    ${palette.render} < ${./config/sway.conf} > "$out/share/atowm/base.conf"
    ${lib.optionalString withTakeAction ''
      echo 'no_focus [app_id="^atowm-action$"]' >> "$out/share/atowm/base.conf"
    ''}
    cat "$out/share/atowm/base.conf" - > "$out/share/atowm/sway.conf" <<'EOF'
    ${bindings.sway}
    EOF
  '';
  preFixup = ''
    ${lib.optionalString withTakeAction ''
      # History needs a stable command across upgrades. Leave the user's codex on PATH alone.
      makeWrapper ${lib.getExe codex} $out/bin/atowm-action-codex
      makeWrapper ${env}/bin/python $out/bin/atowm-take-action \
        --add-flags "-I -m atowm.workspaces.action_terminal"
    ''}
    makeWrapper ${env}/bin/atowm $out/bin/atowm \
      "''${gappsWrapperArgs[@]}" --suffix XDG_DATA_DIRS : "${desktopData}" \
      --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
  '';
  meta = {
    mainProgram = "atowm";
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
    description = "Task-oriented Sway session with workspace-scoped window control";
  };
}
