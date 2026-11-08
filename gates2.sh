#!/usr/bin/env bash
# Usage: gates2.sh <out-suffix> <candidate-dir>. Build the flake's OmniRoute gates for the candidate input. Each gate's rc is recorded separately.
set -uo pipefail
C=$2
O=/home/hal/omniroute-safety-stop-release-20261101/gates-$1
mkdir -m 700 "$O"
cd "$C"
git add -A flake.nix flake.lock
for g in omniroute-runtime omniroute-secret-provenance omniroute-unit omniroute-state-guard omniroute-health omniroute-backup; do
  nix --extra-experimental-features 'nix-command flakes' build --no-link -L --max-jobs 2 --cores 8 \
    "path:$C#checks.x86_64-linux.$g" > "$O/$g.log" 2>&1
  echo "$g=$?" >> "$O/result.txt"
done
echo gates_complete=1 >> "$O/result.txt"
