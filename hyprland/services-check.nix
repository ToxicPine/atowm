# What the shell asks of each service, against the interfaces that the packaged version publishes.
# The shell does not depend on this, so a service that changes never holds back an installation.
{ runCommand, libxml2, hyprland, modemmanager, networkmanager, power-profiles-daemon, systemd, upower }:
let
  # BlueZ publishes none.
  interfaces = runCommand "dbus-interfaces" { nativeBuildInputs = [ libxml2 ]; } ''
    mkdir "$out"
    cp --no-preserve=mode ${networkmanager}/share/dbus-1/interfaces/*.xml "$out"
    cp --no-preserve=mode ${modemmanager}/share/dbus-1/interfaces/*.xml "$out"
    cp --no-preserve=mode ${upower}/share/dbus-1/interfaces/*.xml "$out"
    cp --no-preserve=mode ${systemd}/share/dbus-1/interfaces/*.xml "$out"
    substitute ${power-profiles-daemon.src}/src/org.freedesktop.UPower.PowerProfiles.xml.in \
      "$out/power-profiles-daemon.xml" --subst-var-by dbus_iface org.freedesktop.UPower.PowerProfiles
    # The reader does not know the entities that UPower defines in its files.
    for file in "$out"/*; do
      xmllint --nonet --noent --output "$file" "$file"
    done
  '';
in hyprland.overrideAttrs {
  pname = "atowm-hyprland-services-check";
  dontCargoBuild = true;
  cargoCheckType = "debug";
  cargoTestFlags = [ "--package=atowm-services" ];
  checkFlags = [ "--ignored" ];
  env.ATOWM_DBUS_INTERFACES = interfaces;
  installPhase = ''touch "$out"'';
  dontFixup = true;
}
