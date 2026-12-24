set -euo pipefail
timeout 30 python3 "$1" "$2" 1 --passwordless
timeout 30 python3 "$1" "$2" 1
timeout 30 python3 "$1" "$3" 0
