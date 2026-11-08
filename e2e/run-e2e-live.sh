#!/usr/bin/env bash
# Outer: release mounted read-only, writable route-cache bound over it (as production), no network.
# Usage: run-e2e.sh <lane> <attempt>
set -euo pipefail
R=/home/hal/omniroute-safety-stop-release-20261101
E=$R-driver/e2e
lane=$1 attempt=$2
REL=$3
ST=$R/e2e-$lane-$attempt
mkdir -m 700 "$ST" "$ST/route-cache"
WT=/home/hal/projects/OmniRoute/.claude/worktrees/live-candidate-20261102
cp "$E/seed.ts" "$WT/.probe/seed.ts"
B=/nix/store/lqndphylsxqwbwm804n473pb4sqb98sh-bubblewrap-0.11.2/bin/bwrap
touch "$ST/start-marker"
"$B" --unshare-user --unshare-net --uid 1000 --gid 100 --clearenv --tmpfs / --ro-bind /nix /nix \
  --dir /run --ro-bind /run/current-system /run/current-system --proc /proc --dev /dev --tmpfs /tmp \
  --dir /home --dir /home/hal --ro-bind /home/hal/.codex/packages /home/hal/.codex/packages \
  --ro-bind "$REL" "$REL" --bind "$ST/route-cache" "$REL/dist/.build/next/server/route-cache" \
  --ro-bind "$E" "$E" --ro-bind "$WT" "$WT" --bind "$WT/.probe" "$WT/.probe" \
  --ro-bind /cloud/hermes-dev/artifacts/omniroute /cloud/hermes-dev/artifacts/omniroute --ro-bind /home/hal/omniroute-live-release-20261102/deps /home/hal/omniroute-live-release-20261102/deps \
  --dir "$R" --bind "$ST" "$ST" --setenv PATH /run/current-system/sw/bin \
  /run/current-system/sw/bin/bash "$E/inner-live.sh" "$REL" "$ST" > "$ST/outer.log" 2>&1 || echo "inner_rc=$?" >> "$ST/result.txt"
echo "release_root_files_changed_during_run=$(find "$REL" -newer "$ST/start-marker" | wc -l)" >> "$ST/result.txt"
