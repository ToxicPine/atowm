label=io.github.toxicpine.atowm
agent="${HOME}/Library/LaunchAgents/${label}.plist"
state="${XDG_STATE_HOME:-${HOME}/.local/state}/atowm"
installed="${state}/desktop"

fail() {
  printf '{"error": "%s"}\n' "$2" >&2
  exit "$1"
}

run() {
  # launchd provides neither, and terminals start with both.
  cd "${HOME}" || fail 1 "cannot enter ${HOME}"
  if [[ -z ${LANG:-} ]]; then
    LANG=$(/usr/bin/defaults read -g AppleLocale 2>/dev/null) || LANG=
    LANG=${LANG%%@*}.UTF-8
    [[ -d /usr/share/locale/${LANG} ]] || LANG=C.UTF-8
    export LANG
  fi
  exec wawona-desktop --fullscreen --capture-keys --pc-modifiers \
    --title atowm --icon "${ATOWM_ICON:?}" -- "${ATOWM_SESSION:?}"
}

enable() {
  local package
  package=$(realpath "$0")
  package=${package%/bin/*}
  mkdir -p "${state}" "$(dirname "${agent}")"
  # Keep this version through garbage collection.
  nix-store --realise "${package}" --add-root "${installed}" >/dev/null 2>&1 ||
    fail 1 "cannot keep ${package} in the Nix store"
  cat >"${agent}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${label}</string>
  <key>ProgramArguments</key>
  <array><string>${installed}/bin/atowm-desktop</string><string>login</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardErrorPath</key><string>${state}/desktop.log</string>
</dict>
</plist>
EOF
}

# Started by launchd, which starts it again after a crash. A clean exit, an
# emergency exit included, leaves the standard desktop until the next login.
login() {
  local held now start starts="${TMPDIR:-/tmp}/${label}.starts"
  local -a recent=()
  held=$(/usr/bin/osascript -l JavaScript \
    -e 'ObjC.import("Cocoa"); $.NSEvent.modifierFlags & $.NSEventModifierFlagOption ? "yes" : "no"') || held=no
  if [[ ${held} == yes ]]; then
    exit 0
  fi
  now=$(date +%s)
  if [[ -f ${starts} ]]; then
    while read -r start; do
      if ((now - start < 120)); then
        recent+=("${start}")
      fi
    done <"${starts}"
  fi
  if ((${#recent[@]} >= 3)); then
    rm -f "${starts}"
    printf '{"error": "atowm stopped three times in two minutes, so the standard desktop stays"}\n' >&2
    exit 0
  fi
  printf '%s\n' "${recent[@]}" "${now}" >"${starts}"
  run
}

if (($# > 1)); then
  set -- usage
fi
case "${1:-run}" in
  run) run ;;
  login) login ;;
  enable) enable ;;
  disable) rm -f "${agent}" "${installed}" ;;
  *) fail 2 "Usage: atowm-desktop [run|enable|disable]" ;;
esac
