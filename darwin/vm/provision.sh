#!/usr/bin/env bash
# Runs inside the guest once, over SSH. Safe to repeat.
set -euo pipefail
sudo -n true

# atowm-vm shares the host's network here. See tunnel in vm.sh.
proxy=socks5h://127.0.0.1:1080
export ALL_PROXY=${proxy}
if ! grep -qs "${proxy}" /etc/zshenv; then
  echo "export ALL_PROXY=${proxy}" | sudo tee -a /etc/zshenv >/dev/null
fi
sudo tee /Library/LaunchDaemons/atowm.proxy.plist >/dev/null <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>atowm.proxy</string>
  <key>RunAtLoad</key><true/>
  <key>ProgramArguments</key><array>
    <string>/bin/sh</string><string>-c</string>
    <string>launchctl setenv ALL_PROXY ${proxy}; launchctl kickstart -k system/systems.determinate.nix-daemon</string>
  </array>
</dict></plist>
PLIST

# A larger virtual disk still has the original APFS container size.
store=$(diskutil info -plist / | plutil -extract ParentWholeDisk raw -)
physical=$(diskutil info -plist "${store}" | plutil -extract APFSPhysicalStores.0.APFSPhysicalStore raw - || true)
if [[ -n ${physical} ]]; then
  yes | sudo diskutil repairDisk "${physical%s*}" >/dev/null || true
  sudo diskutil apfs resizeContainer "${physical}" 0 >/dev/null 2>&1 || true
fi

# An idle guest must keep its console session unlocked for GUI tests.
sudo pmset -a sleep 0 displaysleep 0 disksleep 0
defaults -currentHost write com.apple.screensaver idleTime -int 0
sudo sysadminctl -screenLock off -password admin 2>/dev/null || true
sudo defaults write /Library/Preferences/com.apple.loginwindow DisableScreenLock -bool true
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticDownload -bool false

if [[ ! -x /nix/var/nix/profiles/default/bin/nix ]]; then
  curl --proto '=https' --tlsv1.2 -fsSL https://install.determinate.systems/nix |
    sudo ALL_PROXY="${proxy}" sh -s -- install --no-confirm --proxy "${proxy/socks5h/socks5}" --extra-conf "trusted-users = root admin"
fi
sudo launchctl bootout system/atowm.proxy 2>/dev/null || true
sudo launchctl bootstrap system /Library/LaunchDaemons/atowm.proxy.plist
/nix/var/nix/profiles/default/bin/nix --version
sw_vers
csrutil status
df -h /
