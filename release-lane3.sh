#!/usr/bin/env bash
# Assemble + sanitize + validate + whole-tree compare for one lane. Usage: release-lane.sh <lane> <attempt>
set -euo pipefail
R=/home/hal/omniroute-live-release-20261102
D=/home/hal/omniroute-safety-stop-release-20261101-driver
A=${DEPS:?set DEPS to the dependency closure the lane was built with}
lane=$1 attempt=$2
# The shipped node_modules come from this closure: it must match the lane commit's lockfile.
REPO=/home/hal/projects/OmniRoute
cmp -s "$A/package-lock.json" <(git -C "$REPO" show "$(cat "$R/$lane/commit.txt"):package-lock.json") || {
  echo "DEPS lockfile does not match lane $lane's commit: $A" >&2
  exit 3
}
OUT=$R/$lane-release-$attempt
LOG=$R/$lane-release-$attempt.log
exec > "$LOG" 2>&1
set -x
python3 "$D/assemble.py" "$R/$lane" "$A" "$OUT"
# Native addons needing libraries the node process does not provide get a RUNPATH into
# the flake-pinned store paths (evaluated from the NixOS candidate's lock, not typed). The
# system links them from `nixpkgs-held` when the flake declares it (heldPkgs in flake.nix),
# so resolve from the same input; check-omniroute-runtime fails closed if they disagree.
C=${NIXOS_CANDIDATE:?set NIXOS_CANDIDATE to the nixos candidate dir}
X="nix --extra-experimental-features nix-command --extra-experimental-features flakes"
LIBDIRS=""
for p in libsecret glib stdenv.cc.cc.lib; do
  LIBDIRS="$LIBDIRS $($X eval --raw --impure --expr "let f = builtins.getFlake \"path:$C\"; p = (f.inputs.nixpkgs-held or f.inputs.nixpkgs).legacyPackages.x86_64-linux; in (p.lib.getLib p.$p).outPath")/lib"
done
PEL=$($X build --no-link --print-out-paths nixpkgs#patchelf)/bin/patchelf
python3 "$D/patch-native-runpath.py" "$OUT" "$PEL" $LIBDIRS
python3 "$D/public-manifest-policy.py" sanitize "$OUT"
python3 "$D/public-manifest-policy.py" validate "$OUT"
# Informational only (no gate reads it): a full byte comparison against a reference release,
# which re-reads both trees from the HDD pool. Opt in with TREECOMPARE_REF=<release dir>.
if [ -n "${TREECOMPARE_REF:-}" ]; then
  python3 "$D/treecompare.py" "$OUT" "$TREECOMPARE_REF" > "$R/$lane-release-$attempt.treecompare.txt"
fi
echo release_lane_complete=1
