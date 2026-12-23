{ runCommand, writeShellApplication, shellcheck-minimal, coreutils, gnugrep, gitMinimal, gnutar, tart, jq, openssh, rsync, sshpass, vncdo }:
let
  # As strict as every other script here.
  strict = [ "--norc" "--enable=all" "--severity=style" ];
in writeShellApplication {
  name = "atowm-vm";
  inheritPath = false;
  runtimeInputs = [ coreutils gnugrep gitMinimal gnutar tart jq openssh rsync sshpass vncdo ];
  runtimeEnv.PROVISION = runCommand "provision.sh" { nativeBuildInputs = [ shellcheck-minimal ]; } ''
    shellcheck ${toString strict} ${./provision.sh}
    cp ${./provision.sh} "$out"
  '';
  text = builtins.readFile ./vm.sh;
  extraShellCheckFlags = strict;
  meta = {
    description = "Disposable macOS guest for atowm development";
    platforms = [ "aarch64-darwin" ];
  };
}
