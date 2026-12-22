# Linux API surface for ported Wayland packages: headers, hidden functions
# and evdev names. Nothing here talks to a kernel DRM or input device.
{ stdenv, lib, fetchurl, libevdev, libdrm, libinput, python3, xz, epoll-shim }:
stdenv.mkDerivation {
  pname = "atowm-compat";
  version = "1";
  src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./include ./compat.c ./drm.c ./evdev.c ./test.c ]; };
  nativeBuildInputs = [ python3 xz ];
  propagatedBuildInputs = [ epoll-shim ];
  buildPhase = ''
    mkdir -p evdev drm include/{libevdev,libdrm,linux}
    tar -xf ${libevdev.src} -C evdev --strip-components=1
    tar -xf ${libdrm.src} -C drm --strip-components=1
    # The kernel's own codes, as bundled by libevdev. Leave out the structures
    # and ioctls in input.h, which need a kernel to talk to.
    cp evdev/include/linux/linux/input-event-codes.h include/linux/
    {
      echo '#include <linux/input-event-codes.h>'
      grep -E '^#define[[:space:]]+(ID|BUS|MT_TOOL|FF)_' evdev/include/linux/linux/input.h
    } > include/linux/input.h
    cp drm/include/drm/*.h drm/xf86drm.h drm/xf86drmMode.h include/libdrm/
    sed 's/#include <libudev.h>/struct udev; struct udev_device;/' ${libinput.src}/src/libinput.h > include/libinput.h

    # Keep libevdev's real name tables. Only device access is unavailable.
    (cd evdev && python3 libevdev/make-event-names.py include/linux/linux/input.h \
      include/linux/linux/input-event-codes.h > event-names.h)
    cat > include/libevdev/libevdev.h <<'H'
    #ifndef ATOWM_LIBEVDEV_H
    #define ATOWM_LIBEVDEV_H
    #include <linux/input-event-codes.h>
    const char *libevdev_event_type_get_name(unsigned int type);
    const char *libevdev_event_code_get_name(unsigned int type, unsigned int code);
    int libevdev_event_code_from_name(unsigned int type, const char *name);
    #endif
    H
    flags=(-std=gnu11 -O2 -fvisibility=hidden -Wall -Iinclude -Iinclude/libdrm -I${epoll-shim}/include/libepoll-shim)
    $CC "''${flags[@]}" -c compat.c -o compat.o
    $CC "''${flags[@]}" -c drm.c -o drm.o
    $CC "''${flags[@]}" -Wno-unused-const-variable -Ievdev -c evdev.c -o evdev.o
    ar rcs libatowm-compat.a compat.o drm.o evdev.o
    # Meson files probe for librt, whose functions live in libSystem.
    echo 'extern int atowm_empty;' > empty.c
    $CC -c empty.c -o empty.o
    ar rcs librt.a empty.o
  '';
  doCheck = true;
  checkPhase = ''
    $CC -Iinclude -include atowm-compat.h test.c -L. -latowm-compat -o test && ./test
  '';
  installPhase = ''
    mkdir -p $out/lib/pkgconfig
    cp -R include $out/
    cp libatowm-compat.a librt.a $out/lib/
    describe() {
      printf '%s\n' "Name: $1" 'Description: Names and formats without device access' "Version: $2" \
        "Cflags: -I$out/include -I$out/include/libdrm" "Libs: -L$out/lib -latowm-compat" \
        > "$out/lib/pkgconfig/$1.pc"
    }
    describe libevdev ${libevdev.version}
    describe libdrm ${libdrm.version}
  '';
}
