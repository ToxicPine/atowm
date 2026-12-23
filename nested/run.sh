unset ATOWM_NESTED_FULLSCREEN
if (( $# == 1 )) && [[ $1 == --fullscreen ]]; then
  export ATOWM_NESTED_FULLSCREEN=1
elif (( $# != 0 )); then
  echo "Usage: ${0##*/} [--fullscreen]" >&2
  exit 2
fi

: "${XDG_RUNTIME_DIR:?Start atowm-nested from a Wayland session}"
: "${WAYLAND_DISPLAY:?Start atowm-nested from a Wayland session}"
if [[ ${WAYLAND_DISPLAY} != /* ]]; then
  export WAYLAND_DISPLAY="${XDG_RUNTIME_DIR}/${WAYLAND_DISPLAY}"
fi
if [[ ! -S ${WAYLAND_DISPLAY} ]]; then
  echo "Cannot connect to ${WAYLAND_DISPLAY}" >&2
  exit 1
fi

# Keep the compositor's control socket, notification service and workspace history
# separate from an atowm session that may be hosting this window.
runtime=$(mktemp -d "${XDG_RUNTIME_DIR}/atowm-nested.XXXXXXXX")
desktop_pid=
bus_pid=
# Called by the EXIT trap, including interrupted waits.
cleanup() {
  trap '' HUP INT TERM
  for pid in "${desktop_pid}" "${bus_pid}"; do
    if [[ -n ${pid} ]]; then
      kill -TERM "${pid}" 2>/dev/null || true
      wait "${pid}" || true
    fi
  done
  # The document portal unmounts its directory shortly after the bus has gone.
  rm -rf -- "${runtime}" 2>/dev/null || { sleep 1; rm -rf -- "${runtime}"; }
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Kitty can recreate its runtime directory as the last window exits.
# Keep its per-user files outside the compositor's temporary directory.
export KITTY_RUNTIME_DIRECTORY="${KITTY_RUNTIME_DIRECTORY:-${XDG_RUNTIME_DIR}}"
export PIPEWIRE_RUNTIME_DIR="${PIPEWIRE_RUNTIME_DIR:-${XDG_RUNTIME_DIR}}"
if [[ -z ${PULSE_SERVER:-} && -S ${XDG_RUNTIME_DIR}/pulse/native ]]; then
  export PULSE_SERVER="unix:${XDG_RUNTIME_DIR}/pulse/native"
fi
export XDG_RUNTIME_DIR="${runtime}"
export XDG_STATE_HOME="${XDG_STATE_HOME:-${HOME}/.local/state}/atowm-nested"
export XDG_CURRENT_DESKTOP="${ATOWM_COMPOSITOR:?}" XDG_SESSION_DESKTOP="${ATOWM_COMPOSITOR}"
export DESKTOP_SESSION="${ATOWM_COMPOSITOR}" XDG_SESSION_TYPE=wayland
unset KDE_FULL_SESSION DBUS_SESSION_BUS_ADDRESS DBUS_SESSION_BUS_PID DBUS_STARTER_ADDRESS DBUS_STARTER_BUS_TYPE
unset SWAYSOCK I3SOCK HYPRLAND_INSTANCE_SIGNATURE WAYLAND_SOCKET DISPLAY ATOWM_TOKEN ATOWM_SOCKET ATOWM_TASK ATOWM_CWD
export WLR_BACKENDS=wayland WLR_WL_OUTPUTS=0

# Own both children so a signal to just the launcher can stop the desktop before
# removing its sockets. The bus prints its address once it is listening.
coproc BUS { exec dbus-daemon --config-file="${ATOWM_DBUS_CONFIG:?}" --nofork --print-address=1; }
bus_pid=$!
IFS= read -r DBUS_SESSION_BUS_ADDRESS <&"${BUS[0]}"
export DBUS_SESSION_BUS_ADDRESS
"${ATOWM_COMPOSITOR}" --config "${ATOWM_CONFIG:?}" &
desktop_pid=$!
status=0
wait "${desktop_pid}" || status=$?
desktop_pid=
if (( status != 0 )); then
  exit "${status}"
fi
