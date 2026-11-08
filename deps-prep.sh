#!/usr/bin/env bash
# Prepare the dependency closure for one OmniRoute commit, WITH network, outside the build
# sandbox: git archive -> npm ci (root) -> opencode-plugin npm ci + build.
# Usage: deps-prep.sh <commit> <out-dir>   (out-dir must not exist)
set -euo pipefail
REPO=/home/hal/projects/OmniRoute
commit=$1 OUT=$2
mkdir -m 700 "$OUT"
exec > "$OUT.log" 2>&1
set -x
export HOME=/home/hal
# node-gyp (better-sqlite3 13.x builds from source) needs make + python + a C++ compiler.
# Declared here from the system's pinned nixpkgs instead of installed ad hoc on the host.
TOOLS=$(nix --extra-experimental-features 'nix-command flakes' build --no-link --print-out-paths nixpkgs#gnumake nixpkgs#python3 nixpkgs#gcc | sed 's|$|/bin|' | paste -sd:)
export PATH=$TOOLS:/run/current-system/sw/bin
command -v make g++ python3
full=$(git -C "$REPO" rev-parse --verify "$commit^{commit}")
echo "$full" > "$OUT.commit"
git -C "$REPO" archive --format=tar "$full" | tar -x -C "$OUT"
cd "$OUT"
# Same npm the upstream CI uses (config/ci/toolchain.json), not whatever the host ships.
NPMV=$(node -p "require('./config/ci/toolchain.json').npm")
NPM="npx -y npm@$NPMV"
$NPM --version
$NPM ci --no-audit --no-fund
node -e "require('better-sqlite3'); console.log('better_sqlite3_ok')"
cd "@omniroute/opencode-plugin"
if [ -f package-lock.json ]; then $NPM ci --no-audit --no-fund; else $NPM install --no-audit --no-fund; fi
$NPM run build
ls dist
echo deps_prep_complete=1
