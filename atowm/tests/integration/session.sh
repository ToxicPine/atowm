set -euo pipefail
cat "$2" > "$HOME/sway.conf"
echo "output * mode 1440x900" >> "$HOME/sway.conf"
sway -c "$HOME/sway.conf" &
host=$!
trap 'kill "$host" || true' EXIT
for _ in {1..100}; do
    if test -S "$XDG_RUNTIME_DIR"/sway-ipc.*.sock; then break; fi
    sleep 0.05
done
export WAYLAND_DISPLAY=wayland-1
export SWAYSOCK=$(echo "$XDG_RUNTIME_DIR"/sway-ipc.*.sock)
swaymsg -t get_version
timeout 90 python -X faulthandler -u "$1"
