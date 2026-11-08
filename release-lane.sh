#!/usr/bin/env bash
# Assemble + sanitize + validate + whole-tree compare for one lane. Usage: release-lane.sh <lane> <attempt>
set -euo pipefail
R=/home/hal/omniroute-safety-stop-release-20261101
D=$R-driver
A=/cloud/hermes-dev/artifacts/omniroute/3.8.52-custom-c00169897-x86_64-public-manifests-20261029-01
lane=$1 attempt=$2
OUT=$R/$lane-release-$attempt
LOG=$R/$lane-release-$attempt.log
exec > "$LOG" 2>&1
set -x
python3 "$D/assemble.py" "$R/$lane" "$A" "$OUT"
python3 "$D/public-manifest-policy.py" sanitize "$OUT"
python3 "$D/public-manifest-policy.py" validate "$OUT"
python3 "$D/treecompare.py" "$OUT" "$A" > "$R/$lane-release-$attempt.treecompare.txt"
echo release_lane_complete=1
