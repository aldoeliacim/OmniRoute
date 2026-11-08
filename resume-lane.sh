#!/usr/bin/env bash
# Resume a lane after its completed `npm run build`: seed the byte-verified, already-shipped
# @omniroute/opencode-plugin dist (prepublish's own skip path), then run build:cli,
# write-build-sha and the pack dry-run offline. Usage: resume-lane.sh <lane>
set -euo pipefail
R=/home/hal/omniroute-safety-stop-release-20261101
DEPLOYED=/cloud/hermes-dev/artifacts/omniroute/3.8.52-custom-c00169897-x86_64-public-manifests-20261029-01
lane=$1
L=$R/$lane
S=$L/source
exec >> "$L/driver.log" 2>&1
set -x
grep -qx 'build=0' "$L/result.txt"
test -f "$S/.build/next/standalone/server.js"
short=$(git -C /home/hal/projects/OmniRoute rev-parse --short "$(cat "$L/commit.txt")")
# Preserve the failed attempt's evidence before resuming.
mv "$L/build_cli.log" "$L/build_cli-attempt1-network-refused.log"
grep -v '^build_cli=' "$L/result.txt" > "$L/result.txt.new"; printf 'build_cli_attempt1=1\n' >> "$L/result.txt.new"; mv "$L/result.txt.new" "$L/result.txt"
test ! -e "$S/@omniroute/opencode-plugin/dist"
cp -a "$DEPLOYED/@omniroute/opencode-plugin/dist" "$S/@omniroute/opencode-plugin/dist"
sha256sum "$DEPLOYED"/@omniroute/opencode-plugin/dist/* | sed "s#$DEPLOYED/##" > "$L/plugin-dist-seed.sha256"
(cd "$S" && sha256sum -c <(sed 's#  #  #' "$L/plugin-dist-seed.sha256")) > "$L/plugin-dist-seed.check" 2>&1
B=/nix/store/lqndphylsxqwbwm804n473pb4sqb98sh-bubblewrap-0.11.2/bin/bwrap
args=(--unshare-user --uid 0 --gid 0 --unshare-net --clearenv --tmpfs / --ro-bind /nix /nix
  --dir /home --dir /home/hal --dir "$R" --bind "$L" "$L"
  --dir /etc --ro-bind /usr /usr --ro-bind /bin /bin --dir /run --ro-bind /run/current-system /run/current-system
  --proc /proc --dev /dev
  --setenv HOME "$L/home" --setenv SWC_NATIVE_BINDING_CACHE "$L/home/cache" --setenv TMPDIR "$L/tmp"
  --setenv NEXT_TELEMETRY_DISABLED 1 --setenv OMNIROUTE_USE_TURBOPACK 1 --setenv OMNIROUTE_BUILD_SHA "$short"
  --setenv PATH /run/current-system/sw/bin --chdir "$S")
step() {
  local name=$1; shift
  set +e
  "$B" "${args[@]}" "$@" > "$L/$name.log" 2>&1
  local rc=$?
  set -e
  printf '%s=%s\n' "$name" "$rc" >> "$L/result.txt"
  return "$rc"
}
step build_cli /run/current-system/sw/bin/npm run build:cli
step write_build_sha /run/current-system/sw/bin/node scripts/build/write-build-sha.mjs
test "$(cat "$S/dist/BUILD_SHA")" = "$short"
step pack_list /run/current-system/sw/bin/npm pack --dry-run --json --ignore-scripts
printf 'lane_complete=1\n' >> "$L/result.txt"
