#!/run/current-system/sw/bin/bash
# Build the flake's OmniRoute gates for a NixOS candidate. The six gates are independent
# derivations, so they build at once; each records its own rc and log, so a failure still
# names its gate. `--cores 0` gives each build Nix's whole core budget (the secret scanner
# reads it from NIX_BUILD_CORES).
# Usage: gates3.sh <out-suffix> <candidate-dir>
set -uo pipefail
C=$2
O=/home/hal/omniroute-safety-stop-release-20261101/gates-$1
mkdir -m 700 "$O" || exit 1
cd "$C" || exit 1
git add -A flake.nix flake.lock
GATES=(omniroute-runtime omniroute-secret-provenance omniroute-unit omniroute-state-guard omniroute-health omniroute-backup)
declare -A pid
for g in "${GATES[@]}"; do
  nix --extra-experimental-features 'nix-command flakes' build --no-link -L --max-jobs 2 --cores 0 \
    "path:$C#checks.x86_64-linux.$g" > "$O/$g.log" 2>&1 &
  pid[$g]=$!
done
for g in "${GATES[@]}"; do
  wait "${pid[$g]}"
  echo "$g=$?" >> "$O/result.txt"
done
echo gates_complete=1 >> "$O/result.txt"
