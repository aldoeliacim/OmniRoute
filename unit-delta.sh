#!/usr/bin/env bash
# Full unit suite as a regression gate for a branch: a test file is a regression only when it
# fails on the branch AND passes on the base, both re-run serially. Host-environment failures
# (present on the base too) and concurrency flakes (pass serially) therefore never decide it.
# Usage: unit-delta.sh <worktree> <base-sha> <log-dir>    exit 0 = no regression
set -uo pipefail
W=${1:?worktree}; BASE=${2:?base sha}; LOG=${3:?log dir}
REPO=/home/hal/projects/OmniRoute
DEPS=/home/hal/omniroute-live-release-20261102/deps2/node_modules
mkdir -p "$LOG"
RUN=(node --import tsx/esm --import ./open-sse/utils/setupPolyfill.ts --import ./tests/_setup/isolateDataDir.ts --test --test-force-exit)
export DISABLE_SQLITE_AUTO_BACKUP=true
cd "$W" || exit 2
# UNIT_DELTA_REUSE=1 resumes from a recorded full-suite log of the same worktree.
if [ "${UNIT_DELTA_REUSE:-0}" != 1 ] || [ ! -s "$LOG/unit-full.log" ]; then
  timeout 5400 "${RUN[@]}" --test-concurrency=40 --test-reporter=spec tests/unit/*.test.ts > "$LOG/unit-full.log" 2>&1
fi
grep -a -o -E 'test at tests/unit/[^:]+\.test\.ts' "$LOG/unit-full.log" | sed 's/^test at //' | sort -u > "$LOG/unit-failing.txt"
echo "full-suite: $(grep -a -E '^ℹ (pass|fail) ' "$LOG/unit-full.log" | tr '\n' ' ')files-failing=$(wc -l < "$LOG/unit-failing.txt")"
[ -s "$LOG/unit-failing.txt" ] || exit 0
BW=$REPO/.claude/worktrees/base-$(git -C "$REPO" rev-parse --short=10 "$BASE")
[ -d "$BW" ] || git -C "$REPO" worktree add -q --detach "$BW" "$BASE" || exit 2
ln -sfn "$DEPS" "$BW/node_modules"
# Capture first, then match: piping into `grep -q` under pipefail reports SIGPIPE (141) exactly
# when the match succeeds, which turned every failing file into a "flake".
serial_fails() {
  local out
  out=$(cd "$1" && timeout 600 "${RUN[@]}" --test-concurrency=1 "$2" 2>&1)
  grep -a -q -E '^ℹ fail [1-9]' <<<"$out"
}
rc=0
while read -r f; do
  if ! serial_fails "$W" "$f"; then echo "flake      $f"; continue; fi
  if [ ! -e "$BW/$f" ] || ! serial_fails "$BW" "$f"; then echo "REGRESSION $f"; rc=1
  else echo "base-red   $f"; fi
done < "$LOG/unit-failing.txt"
exit $rc
