{ lib, callPackage, stdenvNoCC, runCommand, makeWrapper, python3, gtk3, gtk-layer-shell
, gobject-introspection, sway-unwrapped, grim, pipewire, wireplumber, systemd, brightnessctl, ddcutil, gitMinimal, iw, util-linux
, kitty, adwaita-icon-theme, gsettings-desktop-schemas, wrapGAppsHook3
, openssh, wl-clipboard
, pythonSet, codex, withTakeAction ? false }:
let
  bindings = import ./keybindings.nix { inherit lib; takeAction = withTakeAction; };
  python = pythonSet.override { inherit withTakeAction; };
  viewer = callPackage ../viewer/package.nix { inherit pythonSet; };
  onRemote = callPackage ./on-remote.nix { inherit viewer; };
  palette = callPackage ../common/palette.nix { };
  env = python.mkVirtualEnv "atowm-env" { atowm = lib.optional withTakeAction "take-action"; };
  # No running desktop or remote display service is required on the SSH host.
  hostEnv = python.mkVirtualEnv "atowm-action-host-env" {
    atowm = [ "take-action" ];
    atowm-remote = [ ];
  };
  actionHost = runCommand "atowm-action-host" { nativeBuildInputs = [ makeWrapper ]; } ''
    makeWrapper ${lib.getExe codex} $out/bin/atowm-action-codex
    makeWrapper ${hostEnv}/bin/python $out/bin/atowm-take-action \
      --prefix PATH : "$out/bin:${lib.makeBinPath [ gitMinimal openssh ]}" \
      --add-flags "-I -m atowm.workspaces.action_terminal"
    makeWrapper ${hostEnv}/bin/python $out/bin/atowm-action-host \
      --prefix PATH : "$out/bin:${lib.makeBinPath [ gitMinimal openssh ]}" \
      --add-flags "-I -m atowm.workspaces.action_host"
  '';
  unitTests = lib.fileset.toSource {
    root = ./tests;
    fileset = lib.fileset.difference ./tests (lib.fileset.unions [ ./tests/integration ./tests/keybindings.nix ]);
  };
  desktopData = lib.makeSearchPath "share" [ kitty adwaita-icon-theme ];
  tools = [ sway-unwrapped grim pipewire wireplumber systemd brightnessctl ddcutil gitMinimal iw util-linux kitty
    openssh viewer wl-clipboard ];
in stdenvNoCC.mkDerivation {
  pname = "atowm";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 gitMinimal ];
  buildInputs = [ gtk3 gtk-layer-shell adwaita-icon-theme gsettings-desktop-schemas ];
  passthru = {
    inherit env desktopData withTakeAction actionHost;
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
      ln -s ${actionHost}/bin/* $out/bin/
    ''}
    makeWrapper ${env}/bin/atowm $out/bin/atowm \
      "''${gappsWrapperArgs[@]}" --suffix XDG_DATA_DIRS : "${desktopData}" \
      --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
  '';
  meta = {
    mainProgram = "atowm";
    platforms = lib.platforms.linux;
    description = "Task-oriented Sway session with workspace-scoped window control";
  };
}
