#!/usr/bin/env bash
# Mirror of .github/workflows/quality.yml "Quality gates (all, non-fail-fast)" + the
# typecheck, merge-integrity, docs and test-policy steps, for a PR worktree.
# Usage: pr-gates.sh <worktree> <base-ref>   (base-ref = the PR's merge base, e.g. upstream/release/v3.8.53)
# Prints one line per gate: PASS / FAIL / SKIP (scanner binary absent => SKIP, never PASS).
# Independent gates run concurrently (GATES_JOBS, default 8); the summary keeps gate order.
set -uo pipefail
W=${1:?worktree}; BASE=${2:?base ref}
cd "$W" || exit 2
export JWT_SECRET=ci-lint-secret-with-sufficient-length-for-validation
export API_KEY_SECRET=ci-lint-api-key-secret-long
export DISABLE_SQLITE_AUTO_BACKUP=true
BASE_SHA=$(git merge-base HEAD "$BASE") || exit 2
LOG=${GATES_LOG:-$W/.gates}; mkdir -p "$LOG"
JOBS=${GATES_JOBS:-8}
D=$(cd "$(dirname "$0")" && pwd)
gates=(provider-consistency provider-asset-provenance fetch-targets deps file-size error-helper
  migration-numbering public-creds db-rules known-symbols route-guard-membership test-discovery
  test-runner-api mutation-test-coverage any-budget:t11 build-scope pack-policy complexity-ratchets
  model-lifecycle lockfile duplication dead-code type-coverage compression-budget open-sse-typecheck)
ratchet=(secrets vuln-ratchet workflows openapi-breaking cycles boundary)
order=()
verdict() { # name, cmd... : run synchronously, write the gate's verdict line
  local n=$1; shift
  if "$@" >"$LOG/$n.log" 2>&1; then
    if grep -q -E 'SKIP reason=|\] SKIP\b|binary-absent|not installed, skipping' "$LOG/$n.log"; then echo "SKIP $n"; else echo "PASS $n"; fi
  else echo "FAIL $n"; fi >"$LOG/$n.verdict"
}
throttle() { while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; }
run() { order+=("$1"); throttle; verdict "$@" & }
for g in "${gates[@]}"; do
  f=${g//:/_}
  case "$g" in file-size|complexity-ratchets|dead-code) run "$f" npm run "check:$g" -- --base-ref "$BASE_SHA" ;;
    *) run "$f" npm run "check:$g" ;; esac
done
for g in "${ratchet[@]}"; do
  case "$g" in boundary) run "$g" npm run "check:$g" -- --ratchet --base-ref "$BASE_SHA" ;;
    *) run "$g" npm run "check:$g" -- --ratchet ;; esac
done
run typecheck-core npm run typecheck:core
run dashboard-typecheck npm run check:dashboard-typecheck
run build-typecheck npm run check:build-typecheck
run ts7-ratchet npm run check:ts7-diagnostics-ratchet -- --base-ref "$BASE_SHA"
run changelog-integrity env CHANGELOG_BASE_REF="$BASE_SHA" npm run check:changelog-integrity
run agent-skills-sync npm run check:agent-skills-sync
run test-tla-order npm run check:test-tla-order
# CI builds the test-impact map first; the sibling-test check reads it: one job, in order.
order+=(test-impact-map forgotten-sibling-tests); throttle
{ verdict test-impact-map node "$D/build-test-impact-map.mjs" "$W"
  verdict forgotten-sibling-tests node scripts/check/check-forgotten-sibling-tests.mjs; } &
run api-docs-refs npm run check:api-docs-refs
run docs-all npm run check:docs-all
run gate-manifest npm run check:gate-manifest
# ESLint on files this branch touches, with the repo's bulk-suppressions file exactly as
# `npm run lint` uses it: suppressed legacy errors stay suppressed, new ones fail.
mapfile -t files < <(git diff --name-only --diff-filter=AMR "$BASE_SHA" HEAD -- '*.ts' '*.tsx' '*.mjs' '*.js')
if [ ${#files[@]} -gt 0 ]; then
  run eslint-touched npx eslint --suppressions-location config/quality/eslint-suppressions.json "${files[@]}"
  run prettier-touched npx prettier --check "${files[@]}"
fi
# ci.yml steps the quality manifest does not list: the "i18n UI Coverage" job (all four steps)
# and test-masking against the PR base (CI passes the base the same way).
run i18n-ui-coverage node scripts/i18n/check-ui-keys-coverage.mjs --threshold=65
run i18n-ui-icu npm run check:ui-icu
run i18n-ratio node scripts/i18n/check-translation-ratio.mjs
run i18n-value-drift env BASE_REF="$BASE_SHA" node scripts/i18n/check-ui-value-drift.mjs
run test-masking env GITHUB_BASE_SHA="$BASE_SHA" npm run check:test-masking
# ci.yml PR-context steps, with the PR context CI provides: the base branch name and SHA.
case "$BASE" in */release/*) BASE_BRANCH=release/${BASE##*/release/} ;;
  *) BASE_BRANCH=release/v$(node -p 'require("./package.json").version') ;; esac
run pr-test-policy env GITHUB_BASE_REF="$BASE_BRANCH" GITHUB_BASE_SHA="$BASE_SHA" node scripts/check/check-pr-test-policy.mjs
run pr-self-target env HEAD_REF="$(git rev-parse --abbrev-ref HEAD)" BASE_REF="$BASE_BRANCH" HEAD_SHA="$(git rev-parse HEAD)" BASE_SHA="$BASE_SHA" node scripts/check/check-pr-self-target.mjs
run i18n-new-keys env BASE_REF="$BASE_SHA" node scripts/i18n/check-new-key-coverage.mjs
# The PR-body evidence rule, when the body to publish is given (PR_BODY_FILE).
[ -z "${PR_BODY_FILE:-}" ] || run pr-evidence env PR_BODY="$(cat "$PR_BODY_FILE")" npm run check:pr-evidence
# Pins in OTHER suites (registry characterization, inventories, goldens) only show up in the
# full unit suite; failures are judged against the base so host-red files never decide it.
[ "${SKIP_UNIT_DELTA:-0}" = 1 ] || run unit-delta "$D/unit-delta.sh" "$W" "$BASE_SHA" "$LOG/unit-delta"
wait
summary=()
for n in "${order[@]}"; do
  # A gate whose job died without a verdict is a failure, never a silent pass.
  if [ -s "$LOG/$n.verdict" ]; then summary+=("$(cat "$LOG/$n.verdict")"); else summary+=("FAIL $n"); fi
done
printf '%s\n' "${summary[@]}" | tee "$LOG/SUMMARY"
! printf '%s\n' "${summary[@]}" | grep -q '^FAIL'
