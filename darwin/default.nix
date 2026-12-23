# The Wayland desktop's dependencies, built for Darwin from the same nixpkgs
# recipes as on Linux. Everything else comes from nixpkgs unchanged, so its
# binary cache still applies.
{ lib, pkgs, wawona }:
lib.makeScope pkgs.newScope (self:
let
  inherit (self) callPackage compat wayland;

  # Force the compatibility header in and give each image its own copy of
  # the functions, ahead of the system libraries they adjust.
  port = package: change: package.overrideAttrs (old: let
    changes = change old;
    strings = name: toString (old.env.${name} or old.${name} or "") + " " + toString (changes.${name} or "");
  in {
    buildInputs = (old.buildInputs or [ ]) ++ [ compat ];
    meta = removeAttrs old.meta [ "badPlatforms" ] // { platforms = lib.platforms.unix; };
  } // removeAttrs changes [ "NIX_CFLAGS_COMPILE" "NIX_LDFLAGS" ] // {
    env = (old.env or { }) // (changes.env or { }) // {
      NIX_CFLAGS_COMPILE = "-include ${compat}/include/atowm-compat.h ${strings "NIX_CFLAGS_COMPILE"}";
      NIX_LDFLAGS_BEFORE = "${compat}/lib/libatowm-compat.a";
      NIX_LDFLAGS = strings "NIX_LDFLAGS";
    };
  });

  # Drop inputs that only exist to reach Linux kernel devices.
  without = names: lib.filter (input: input != null && !lib.elem (lib.getName input) names);
in {
  inherit port;
  compat = callPackage ./compat { inherit (pkgs) libevdev libdrm libinput; };
  libdrm = compat;
  libevdev = compat;
  libinput = compat;

  wayland = port (pkgs.wayland.override { withDocumentation = false; }) (_: {
    # Follow the BSD path: epoll-shim, without hiding non-POSIX interfaces.
    postPatch = ''
      substituteInPlace meson.build --replace-fail \
        "['freebsd', 'openbsd']" "['freebsd', 'openbsd', 'darwin']"
    '';
    propagatedBuildInputs = [ pkgs.epoll-shim ];
  });

  wlroots_0_20 = port (pkgs.wlroots_0_20.override { inherit wayland; enableXWayland = false; }) (old: {
    outputs = [ "out" ];
    nativeBuildInputs = without [ "glslang" ] old.nativeBuildInputs;
    buildInputs = [ compat wayland pkgs.wayland-protocols pkgs.libxkbcommon pkgs.pixman pkgs.lcms2 ];
    propagatedBuildInputs = [ compat ];
    patches = (old.patches or [ ]) ++ [ ./patches/wlroots.patch ];
    postPatch = (old.postPatch or "") + ''
      # ld64 has no version scripts.
      substituteInPlace meson.build --replace-fail "	link_args: symbols_flag," ""
    '';
    mesonFlags = [
      "-Dauto_features=disabled"
      "-Dcolor-management=enabled"
      "-Dexamples=false"
      "-Dwerror=false"
      "-Dbackends=[]"
      "-Drenderers=[]"
      "-Dallocators=[]"
    ];
    postFixup = "";
  });

  sway-unwrapped = port (pkgs.sway-unwrapped.override {
    inherit wayland;
    inherit (self) swaybg wlroots_0_20 libevdev libinput libdrm;
    enableXWayland = false;
  }) (old: {
    buildInputs = without [ "libGL" "libglvnd" ] old.buildInputs;
    patches = old.patches ++ [ ./patches/sway.patch ];
    mesonFlags = [ "-Dwerror=false" "-Dtray=disabled" "-Dsd-bus-provider=basu" ];
  });

  libdecor = port (pkgs.libdecor.override { inherit wayland; inherit (self) gtk3; }) (_: {
    # Meson names plugins after the platform's shared library suffix.
    postPatch = ''
      substituteInPlace src/libdecor.c --replace-fail '".so"' '".dylib"'
    '';
  });

  swaybg = port (pkgs.swaybg.override { inherit wayland; }) (_: { });
  grim = port (pkgs.grim.override { inherit wayland; }) (_: { });
  wl-clipboard = port (pkgs.wl-clipboard.override { inherit wayland; xdg-utils = { meta.broken = true; }; }) (_: { });

  fcft = port pkgs.fcft (_: { doCheck = false; });
  # Profile-guided builds run a headless compositor, so leave them out.
  foot = port (pkgs.foot.override { inherit wayland; inherit (self) fcft; allowPgo = false; }) (old: {
    patches = (old.patches or [ ]) ++ [ ./patches/foot.patch ];
    # Two of its names mean something else in Darwin's headers, and it would
    # report every buffer that Darwin cannot seal.
    postPatch = (old.postPatch or "") + ''
      sed -i 's/^send(/source_send(/; s/\.send = &send,/.send = \&source_send,/' selection.c
      sed -i 's/struct environ /struct child_environ /' slave.c
      sed -i '/failed to seal SHM/d' shm.c
      # Terminfo folders are named in hexadecimal on case-insensitive volumes.
      substituteInPlace meson.build --replace-fail 'output: terminfo_base_name[0],' "output: '66',"
    '';
  });

  # GDK checks for EGL while building its Wayland backend. Cairo draws
  # everything atowm uses, so no EGL library is needed at run time.
  libepoxy = pkgs.libepoxy.overrideAttrs (old: {
    mesonFlags = old.mesonFlags ++ [ "-Degl=yes" "-Dtests=false" ];
    doCheck = false;
    postPatch = (old.postPatch or "") + ''
      substituteInPlace src/dispatch_common.h --replace-fail "PLATFORM_HAS_EGL 0" "PLATFORM_HAS_EGL ENABLE_EGL"
      sed -i '/^#if defined(__APPLE__)$/a\#define EGL_LIB "libEGL.dylib"' src/dispatch_common.c
    '';
    propagatedBuildInputs = (old.propagatedBuildInputs or [ ]) ++ [
      (pkgs.runCommand "egl-headers" { } ''
        mkdir -p $out/include
        cp -R ${pkgs.libglvnd.src}/include/{EGL,KHR} $out/include/
      '')
    ];
  });

  gtk3 = port (pkgs.gtk3.override {
    inherit wayland;
    inherit (self) libepoxy;
    waylandSupport = true;
    x11Support = false;
    xineramaSupport = false;
    cupsSupport = false;
    trackerSupport = false;
  }) (old: {
    NIX_CFLAGS_COMPILE = "-DWL_EGL_PLATFORM";
    postPatch = (old.postPatch or "") + ''
      sed -i '/^if os_darwin$/,/^endif$/ { /wayland_enabled = false/d; }' meson.build
      # GLib has no desktop files here, so launches carry no startup name.
      sed -i '/gio\/gdesktopappinfo.h/d' gdk/wayland/gdkapplaunchcontext-wayland.c
    '';
    mesonFlags = old.mesonFlags ++ [ "-Dwayland_backend=true" "-Dquartz_backend=false" "-Dexamples=false" ];
  });
  wrapGAppsHook3 = pkgs.wrapGAppsHook3.override { inherit (self) gtk3; };

  gtk-layer-shell = port (pkgs.gtk-layer-shell.override { inherit wayland; inherit (self) gtk3; }) (_: {
    outputs = [ "out" "dev" ];
    outputBin = "out";
    mesonFlags = [ "-Ddocs=false" "-Dexamples=false" "-Dtests=false" "-Dvapi=false" ];
  });
  wawona-desktop = callPackage ./wawona.nix { src = wawona; };
  wawona-app = callPackage ./app-bridge.nix { src = wawona; };
  atowm-mac = callPackage ./helper/package.nix { };
  foot-config = callPackage ./foot.nix { palette = callPackage ../common/palette.nix { }; };

  # The display server for macOS remotes. Its libraries know the BSDs.
  aml = port pkgs.aml (_: { });
  neatvnc = port (pkgs.neatvnc.override { inherit (self) aml libdrm; ffmpeg = null; libgbm = null; }) (old: {
    buildInputs = without [ ] old.buildInputs ++ [ compat ];
    mesonFlags = [ "-Dtests=false" "-Dh264=disabled" "-Dgbm=disabled" ];
    doCheck = false;
  });
  wayvnc = port (pkgs.wayvnc.override { inherit wayland; inherit (self) aml neatvnc libdrm; libgbm = null; pam = null; }) (old: {
    buildInputs = without [ ] old.buildInputs ++ [ compat ];
    # Darwin cannot write to shm_open's memory, which it would use otherwise.
    NIX_CFLAGS_COMPILE = "-DHAVE_MEMFD -DHAVE_MEMFD_CREATE";
    # Darwin's own strlcpy is a macro.
    postPatch = (old.postPatch or "") + ''
      echo '#include <string.h>' > include/strlcpy.h
      sed -i "/strlcpy.c/d" meson.build
    '';
    mesonFlags = [ "-Dtests=false" "-Dpam=disabled" "-Dscreencopy-dmabuf=disabled" ];
    doCheck = false;
  });

  gtk-vnc = port (pkgs.gtk-vnc.override { inherit (self) gtk3; }) (_: { });
})
