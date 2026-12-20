: "${XDG_RUNTIME_DIR:?Start atowm-nested from a Wayland session}"
: "${WAYLAND_DISPLAY:?Start atowm-nested from a Wayland session}"
if [[ $WAYLAND_DISPLAY != /* ]]; then
  export WAYLAND_DISPLAY="$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
fi
if [[ ! -S $WAYLAND_DISPLAY ]]; then
  echo "Cannot connect to $WAYLAND_DISPLAY" >&2
  exit 1
fi

# Keep Sway's control socket, notification service and workspace history
# separate from an atowm session that may be hosting this window.
runtime=$(mktemp -d "$XDG_RUNTIME_DIR/atowm-nested.XXXXXXXX")
trap 'rm -rf -- "$runtime"' EXIT
# Kitty can recreate its runtime directory as the last window exits.
# Keep its per-user files outside the compositor's temporary directory.
export KITTY_RUNTIME_DIRECTORY="${KITTY_RUNTIME_DIRECTORY:-$XDG_RUNTIME_DIR}"
export PIPEWIRE_RUNTIME_DIR="${PIPEWIRE_RUNTIME_DIR:-$XDG_RUNTIME_DIR}"
export XDG_RUNTIME_DIR="$runtime"
export XDG_STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}/atowm-nested"
export XDG_CURRENT_DESKTOP=sway XDG_SESSION_TYPE=wayland
unset SWAYSOCK I3SOCK WAYLAND_SOCKET DISPLAY ATOWM_TOKEN ATOWM_SOCKET ATOWM_TASK ATOWM_TILE ATOWM_APP ATOWM_CWD
export WLR_BACKENDS=wayland WLR_WL_OUTPUTS=0
dbus-run-session --config-file="$ATOWM_DBUS_CONFIG" -- sway --config "$ATOWM_CONFIG"
