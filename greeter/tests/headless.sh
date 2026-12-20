set -euo pipefail
printf '%s\n' 'default_border none' 'output * mode 1280x720' > "$HOME/sway.conf"
sway -c "$HOME/sway.conf" &
host=$!
trap 'kill "$host" || true' EXIT
export WAYLAND_DISPLAY=wayland-1
for _ in {1..100}; do
    if test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"; then break; fi
    sleep 0.05
done
timeout 30 python3 "$1" "$2" 1 --passwordless
timeout 30 python3 "$1" "$2" 1
timeout 30 python3 "$1" "$3" 0
