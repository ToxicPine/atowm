set -euo pipefail
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/fixture.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Console tools
Keywords=kitTY;fixture;
Exec=echo "two words" %c %i %k %% %U
Terminal=true
Icon=missing-test-icon
Path=$HOME/.config
EOF
cat > "$HOME/.local/share/applications/backend.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Backend wrapper
Exec=sh -c "env > $HOME/backend-env"
X-Atowm-RemoteBackend=true
EOF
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
atowm-viewer --help >/dev/null
if [[ $# -gt 2 ]]; then timeout 50 python -X faulthandler -u "$3"; fi
timeout 180 python -X faulthandler -u "$1"
