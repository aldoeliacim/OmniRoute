#!/usr/bin/env bash
# Prove the four checks reject bad input, using disposable source copies only.
# Usage: bash check-gate-test.sh [flake-reference-or-source-directory]
# Requires Nix with flakes, Python 3 and the usual coreutils; no rebuild/switch.
set -euo pipefail

if (( $# > 1 )); then
  printf 'Usage: %s [flake-reference-or-source-directory]\n' "$0" >&2
  exit 2
fi
source_ref=${1:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)}
work=$(mktemp -d /tmp/chill-gate-test.XXXXXX)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# Metadata gives an immutable Nix-store snapshot. Git flakes include tracked
# working-tree contents (including dirty files), not untracked backups/secrets.
# An explicit path flake includes its whole directory: use a curated copy.
nix flake metadata --no-write-lock-file --json "$source_ref" > "$work/metadata.json"
source_path=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["path"])' "$work/metadata.json")
cp -R -- "$source_path" "$work/baseline"
chmod -R u+w "$work/baseline"

check() {
  nix build --no-link --no-write-lock-file --print-build-logs \
    "path:$tree#checks.x86_64-linux.$1"
}

expect_pass() {
  local gate=$1
  if check "$gate"; then
    printf 'PASS: baseline %s\n' "$gate"
  else
    printf 'FAIL: baseline %s rejected valid source\n' "$gate" >&2
    exit 1
  fi
}

expect_reject() {
  local gate=$1 label=$2
  if check "$gate"; then
    printf 'FAIL: %s accepted deliberately broken input\n' "$label" >&2
    exit 1
  else
    printf 'PASS: %s rejected deliberately broken input\n' "$label"
  fi
}

fixture() {
  tree="$work/$1"
  cp -R -- "$work/baseline" "$tree"
}

tree="$work/baseline"
for gate in format statix deadnix chill-automation; do
  expect_pass "$gate"
done

fixture format
printf '{a=1;}\n' > "$tree/chill-automation/arr/.gate-fixture.nix"
expect_reject format 'nested/hidden Nix formatting'

fixture statix
printf '{ x = let in 1; }\n' > "$tree/chill-automation/arr/gate-fixture.nix"
expect_reject statix 'statix empty let'

fixture deadnix
printf '{ unused, ... }: { }\n' > "$tree/chill-automation/arr/.gate-fixture.nix"
expect_reject deadnix 'deadnix unused argument'

fixture shellcheck
printf '%s\n' '#!/usr/bin/env bash' "printf '%s\\n' \$gate_unquoted" \
  > "$tree/chill-automation/monitor/payloads/gate-fixture.sh"
expect_reject chill-automation 'ShellCheck unquoted expansion'

fixture shell-exit
# Keep the existing tests intact; a clean-syntax, clean-ShellCheck failure after
# them must still stop the derivation before it can create its success output.
printf '\nexit 23\n' >> "$tree/chill-automation/monitor/tests/run.sh"
expect_reject chill-automation 'shell test runner exit 23'

printf 'PASS: all four baselines and five negative cases; source tree untouched\n'
