#!/usr/bin/env bash
# For one candidate branch: run ITS test files against current upstream code (still needed?),
# then rebase the branch onto upstream and run them again (does the fix still work?).
# Usage: eval-candidate.sh <branch>
set -uo pipefail
B=$1
REPO=/home/hal/projects/OmniRoute
U=upstream/release/v3.8.53
DEPS=/home/hal/omniroute-live-release-20261102/deps2/node_modules
SAFE=$(echo "$B" | tr '/' '_')
W=/home/hal/.hermes/cache/scratch/eval/$SAFE
OUT=/home/hal/.hermes/cache/scratch/eval/$SAFE.txt
mkdir -p /home/hal/.hermes/cache/scratch/eval
: > "$OUT"
cd "$REPO"
MB=$(git merge-base "$B" "$U")
TESTS=$(git diff --name-only --diff-filter=AM "$MB" "$B" -- 'tests/*.test.ts' 'tests/**/*.test.ts' | sort -u)
echo "tests: $(echo $TESTS)" >> "$OUT"
[ -n "$TESTS" ] || { echo "verdict=NO_TESTS" >> "$OUT"; exit 0; }
git worktree add -q --detach "$W" "$U" >/dev/null 2>&1
ln -sfn "$DEPS" "$W/node_modules"
run() {  # label
  (cd "$W" && DISABLE_SQLITE_AUTO_BACKUP=true timeout 600 node --import tsx/esm \
     --import ./open-sse/utils/setupPolyfill.ts --import ./tests/_setup/isolateDataDir.ts \
     --test --test-force-exit --test-concurrency=8 $TESTS 2>&1 | grep -a -E '^ℹ (tests|pass|fail)' | tr '\n' ' ') >> "$OUT"
  echo " <- $1" >> "$OUT"
}
# 1. the branch's tests on upstream code (support files the tests import come along too)
for f in $(git diff --name-only --diff-filter=AM "$MB" "$B" -- 'tests/*'); do
  mkdir -p "$W/$(dirname "$f")"; git show "$B:$f" > "$W/$f"
done
run "branch tests on UPSTREAM code"
# 2. rebase the branch's commits onto upstream
git -C "$W" checkout -q -- . 2>/dev/null; git -C "$W" clean -qfd tests 2>/dev/null
git -C "$W" checkout -q -B "eval/$SAFE" "$U"
if git -C "$W" cherry-pick -x "$MB..$B" > "$W.cp.log" 2>&1; then
  echo "rebase=clean" >> "$OUT"; run "branch rebased onto upstream"
else
  echo "rebase=CONFLICT $(git -C "$W" diff --name-only --diff-filter=U | tr '\n' ' ')" >> "$OUT"
  git -C "$W" cherry-pick --abort >/dev/null 2>&1
fi
git -C "$W" log --oneline "$U..HEAD" >> "$OUT"
