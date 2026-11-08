#!/usr/bin/env bash
# Fresh-root offline release build of one OmniRoute commit, using the deployed x86_64
# dependency closure. Usage: build-lane.sh <lane> <commit>
# Writes only under $R/<lane>. Never touches production state or prior artifacts.
set -euo pipefail
R=/home/hal/omniroute-safety-stop-release-20261101
REPO=/home/hal/projects/OmniRoute
DEPLOYED=/cloud/hermes-dev/artifacts/omniroute/3.8.52-custom-c00169897-x86_64-public-manifests-20261029-01
lane=$1 commit=$2
L=$R/$lane
mkdir -m 700 "$L"            # fails if the lane already exists: fresh root only
mkdir -m 700 "$L/source" "$L/tmp" "$L/home" "$L/home/cache"
exec > "$L/driver.log" 2>&1
set -x
full=$(git -C "$REPO" rev-parse --verify "$commit^{commit}")
short=$(git -C "$REPO" rev-parse --short "$full")
printf '%s\n' "$full" > "$L/commit.txt"
git -C "$REPO" archive --format=tar "$full" | tar -x -C "$L/source"
cp -a "$DEPLOYED/node_modules" "$L/source/node_modules"
B=/nix/store/lqndphylsxqwbwm804n473pb4sqb98sh-bubblewrap-0.11.2/bin/bwrap
S=$L/source
args=(--unshare-user --uid 0 --gid 0 --unshare-net --clearenv --tmpfs / --ro-bind /nix /nix
  --dir /home --dir /home/hal --dir "$R" --bind "$L" "$L"
  --dir /etc --ro-bind /usr /usr --ro-bind /bin /bin --dir /run --ro-bind /run/current-system /run/current-system
  --proc /proc --dev /dev
  --setenv HOME "$L/home" --setenv SWC_NATIVE_BINDING_CACHE "$L/home/cache" --setenv TMPDIR "$L/tmp"
  --setenv NEXT_TELEMETRY_DISABLED 1 --setenv OMNIROUTE_USE_TURBOPACK 1 --setenv OMNIROUTE_BUILD_SHA "$short"
  --setenv PATH /run/current-system/sw/bin --chdir "$S")
"$B" "${args[@]}" /run/current-system/sw/bin/python3 -c 'import socket; s=socket.socket(); s.settimeout(2); rc=s.connect_ex(("203.0.113.1",9)); assert rc != 0; print("no_egress", rc)' > "$L/isolation-probe.txt" 2>&1
step() {
  local name=$1; shift
  set +e
  "$B" "${args[@]}" "$@" > "$L/$name.log" 2>&1
  local rc=$?
  set -e
  printf '%s=%s\n' "$name" "$rc" >> "$L/result.txt"
  return "$rc"
}
step build /run/current-system/sw/bin/npm run build
test -f "$S/.build/next/standalone/server.js"
# Seed the already-shipped, byte-verified opencode-plugin dist (prepublish's own skip path):
# the sandbox has no network for the plugin's separate npm install.
test ! -e "$S/@omniroute/opencode-plugin/dist"
cp -a "$DEPLOYED/@omniroute/opencode-plugin/dist" "$S/@omniroute/opencode-plugin/dist"
(cd "$DEPLOYED" && sha256sum @omniroute/opencode-plugin/dist/*) > "$L/plugin-dist-seed.sha256"
(cd "$S" && sha256sum -c "$L/plugin-dist-seed.sha256") > "$L/plugin-dist-seed.check" 2>&1
step build_cli /run/current-system/sw/bin/npm run build:cli
step write_build_sha /run/current-system/sw/bin/node scripts/build/write-build-sha.mjs
test "$(cat "$S/dist/BUILD_SHA")" = "$short"
step pack_list /run/current-system/sw/bin/npm pack --dry-run --json --ignore-scripts
printf 'lane_complete=1\n' >> "$L/result.txt"
