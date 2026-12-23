# Disposable macOS guest for building and testing atowm on Darwin. Every
# privileged experiment happens inside the guest, never on this Mac.
state="${ATOWM_VM_STATE:-${HOME}/.local/share/atowm-vm}"
export TART_HOME="${state}/home"
# Tart otherwise drops the 30 GB base image to make room for a clone.
export TART_NO_AUTO_PRUNE=1
vm="${ATOWM_VM:-atowm-darwin}"
image="${ATOWM_VM_IMAGE:-ghcr.io/cirruslabs/macos-tahoe-base:latest}"
account="${ATOWM_VM_USER:-admin}"
key="${state}/id_ed25519"
umask 077
mkdir -p "${TART_HOME}"

usage() {
  cat >&2 <<'USAGE'
Usage: atowm-vm COMMAND
  create                Pull macOS, provision SSH and Nix, save the "clean" snapshot
  start [--recovery]    Boot headless with a host-side VNC console
  stop                  Shut down, forcing power off after 60 seconds
  ip                    Print the guest address
  ssh [-- COMMAND...]   Open a shell or run one command
  push SOURCE DEST      Mirror a Git checkout into the guest, uncommitted work included
  pull SOURCE DEST      Copy a file or directory out of the guest
  shot FILE.png         Capture the console, even without WindowServer or SSH
  type TEXT | key KEY   Send console input, for example in Recovery
  click X Y             Click the console in framebuffer pixels
  console ACTION...     Send any vncdo actions, such as drags and held keys
  save NAME             Snapshot the stopped guest (copy-on-write)
  restore NAME          Replace the guest with a snapshot
  list                  List the guest and its snapshots
  destroy               Delete the guest and every snapshot
USAGE
  exit 2
}
fail() { echo "atowm-vm: $*" >&2; exit 1; }
# Sets `found` and `on` for one guest or snapshot.
look() {
  local record
  record=$(tart get "$1" --format json 2>/dev/null || true)
  found=${record:+yes}
  on=
  if [[ ${record} =~ \"Running\"\ *:\ *true ]]; then on=yes; fi
}
address() { tart ip "${vm}" --wait "${1:-0}"; }

# The guest is recreated often. Pin nothing in the user's known_hosts.
options() {
  ssh_options=(-F /dev/null -i "${key}" -o IdentitiesOnly=yes -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5
    -o ServerAliveInterval=5 -o ServerAliveCountMax=6)
}
guest() {
  options
  local host
  host=$(address)
  # Like ssh itself, the remote shell interprets the joined arguments.
  local command=(ssh "${ssh_options[@]}" "${account}@${host}" "$@")
  "${command[@]}"
}

# Packets the guest sends directly are lost when this Mac routes through a VPN.
# Lend it a SOCKS proxy from an ordinary SSH process instead of changing routes.
tunnel() {
  if "$0" ssh -- nc -z 127.0.0.1 1080 2>/dev/null; then return; fi
  options
  local host
  host=$(address)
  (trap '' HUP && exec ssh "${ssh_options[@]}" -N -R 127.0.0.1:1080 -o ExitOnForwardFailure=yes \
    "${account}@${host}") >"${state}/tunnel.log" 2>&1 </dev/null &
  for ((i = 0; i < 50; i++)); do
    if "$0" ssh -- nc -z 127.0.0.1 1080 2>/dev/null; then return; fi
    sleep 0.2
  done
  fail "could not share the network: $(<"${state}/tunnel.log")"
}

start() {
  look "${vm}"
  [[ -n ${found} ]] || fail "no guest named ${vm}. Run create first."
  if [[ -n ${on} ]]; then
    [[ -n ${unprovisioned-} ]] || tunnel
    return
  fi
  local flags=(--no-audio --no-clipboard --vnc-experimental --no-graphics)
  if [[ ${1-} == --recovery ]]; then flags+=(--recovery); fi
  rm -f "${state}/console"
  # Survive the calling shell, but keep the VNC password off the terminal.
  (trap '' HUP && exec tart run "${flags[@]}" "${vm}") >"${state}/run.log" 2>&1 </dev/null &
  local pid=$!
  for ((i = 0; i < 300; i++)); do
    if grep -Eo 'vnc://[^ ]*[0-9]' "${state}/run.log" >"${state}/console"; then break; fi
    kill -0 "${pid}" 2>/dev/null || fail "guest did not start: $(<"${state}/run.log")"
    sleep 0.2
  done
  [[ -s ${state}/console ]] || fail "no VNC console"
  if [[ ${1-} == --recovery ]]; then return; fi
  for ((i = 0; i < 90; i++)); do
    if "$0" ip >/dev/null 2>&1; then
      if [[ -n ${unprovisioned-} ]]; then return; fi
      # Its volume and daemon come up well after SSH does.
      if "$0" ssh -- nix store info >/dev/null 2>&1; then
        tunnel
        return
      fi
    fi
    sleep 2
  done
  fail "guest booted without SSH or Nix"
}

# Tart only cuts the power, which loses recent writes. Ask macOS first.
stop() {
  look "${vm}"
  [[ -n ${on} ]] || return 0
  if "$0" ssh -- sync 2>/dev/null; then
    # The connection drops as macOS goes down, so its status says nothing.
    "$0" ssh -- sudo shutdown -h now >/dev/null 2>&1 || true
    for ((i = 0; i < 120; i++)); do
      look "${vm}"
      [[ -n ${on} ]] || return 0
      sleep 0.5
    done
  fi
  tart stop "${vm}" --timeout 0
}

console() {
  local url port password
  url=$(<"${state}/console")
  [[ ${url} =~ vnc://:?([^@]*)@([^:]+):([0-9]+) ]] || fail "unexpected console address"
  password="${BASH_REMATCH[1]}" port="${BASH_REMATCH[3]}"
  vncdo --server "${BASH_REMATCH[2]}::${port}" --password "${password}" --timeout 30 "$@"
}

create() {
  look "${vm}-clean"
  [[ -z ${found} ]] || fail "${vm} already exists. Use restore or destroy."
  # Without a clean snapshot, an earlier attempt stopped partway. Continue it.
  look "${vm}"
  if [[ -z ${found} ]]; then
    tart pull "${image}"
    tart clone "${image}" "${vm}"
    tart set "${vm}" --cpu "${ATOWM_VM_CPUS:-8}" --memory "${ATOWM_VM_MEMORY:-10240}" \
      --disk-size "${ATOWM_VM_DISK:-100}" --display 1600x1000 --random-mac
  fi
  [[ -f ${key} ]] || ssh-keygen -q -t ed25519 -N '' -C atowm-vm -f "${key}"
  unprovisioned=1 start
  options
  local host
  host=$(address 60)
  # The image documents admin/admin. Swap it for a key at once. SSH answers a
  # little before macOS can check passwords.
  for ((i = 0; i < 10; i++)); do
    if "$0" ssh -- true 2>/dev/null; then break; fi
    sshpass -p admin ssh "${ssh_options[@]}" -o IdentityAgent=none -o PubkeyAuthentication=no \
      -o NumberOfPasswordPrompts=1 "${account}@${host}" \
      "umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys" <"${key}.pub" || sleep 3
  done
  tunnel
  guest bash -s <"${PROVISION:?}"
  stop
  tart clone "${vm}" "${vm}-clean"
}

# Commands that need an argument.
case "${1-}" in
  shot | type | key | save | restore) [[ $# == 2 ]] || usage ;;
  click) [[ $# == 3 ]] || usage ;;
  *) ;;
esac

case "${1-}" in
  create) create ;;
  start) start "${2-}" ;;
  stop) stop ;;
  ip) address ;;
  ssh)
    shift
    if [[ ${1-} == -- ]]; then shift; fi
    guest "$@"
    ;;
  push)
    [[ $# == 3 ]] || usage
    destination=$(printf %q "$3")
    work=$(mktemp -d)
    trap 'rm -rf "${work}"' EXIT
    # Send exactly what Git lists, less anything deleted but not yet staged.
    git -C "$2" ls-files -co --exclude-standard -z >"${work}/listed"
    while IFS= read -r -d '' path; do
      if [[ -e $2/${path} || -L $2/${path} ]]; then printf '%s\0' "${path}"; fi
    done <"${work}/listed" >"${work}/present"
    tar --null --no-recursion -C "$2" -cf "${work}/tree.tar" -T "${work}/present"
    guest "set -e; new=\$(mktemp -d \"\$HOME/.push.XXXXXX\"); tar -xf - -C \"\$new\"
      mkdir -p \"\$(dirname ${destination})\"; rm -rf ${destination}; mv \"\$new\" ${destination}" \
      <"${work}/tree.tar"
    ;;
  pull)
    [[ $# == 3 ]] || usage
    options
    host=$(address)
    rsync -a -e "ssh ${ssh_options[*]}" "${account}@${host}:$2" "$3"
    ;;
  # A new connection can start with a blank placeholder.
  shot) console pause 0.5 capture "${2}" ;;
  type) console type "${2}" ;;
  key) console key "${2}" ;;
  console)
    shift
    [[ $# -gt 0 ]] || usage
    console "$@"
    ;;
  click) console move "${2}" "${3}" click 1 ;;
  save)
    look "${vm}"
    [[ -z ${on} ]] || fail "stop the guest first"
    look "${vm}-${2}"
    if [[ -n ${found} ]]; then tart delete "${vm}-$2"; fi
    tart clone "${vm}" "${vm}-$2"
    ;;
  restore)
    look "${vm}-${2}"
    [[ -n ${found} ]] || fail "no snapshot named $2"
    stop
    look "${vm}"
    if [[ -n ${found} ]]; then tart delete "${vm}"; fi
    tart clone "${vm}-$2" "${vm}"
    ;;
  list) tart list --source local ;;
  destroy)
    stop
    names=$(tart list --source local --quiet)
    while read -r name; do
      if [[ ${name} == "${vm}" || ${name} == "${vm}"-* ]]; then tart delete "${name}"; fi
    done <<<"${names}"
    ;;
  *) usage ;;
esac
