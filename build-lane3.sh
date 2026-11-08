#!/usr/bin/env bash
# Fresh-root offline release build of one OmniRoute commit, using the deployed x86_64
# dependency closure. Usage: build-lane.sh <lane> <commit>
# Writes only under $R/<lane>. Never touches production state or prior artifacts.
set -euo pipefail
R=/home/hal/omniroute-live-release-20261102
REPO=/home/hal/projects/OmniRoute
DEPS=${DEPS:?set DEPS to a dependency closure prepared for this commit (deps-prep.sh)}
lane=$1 commit=$2
# The closure must be the npm ci of this commit's own lockfile; a stale one builds a broken
# release (missing modules) or, worse, a different dependency set than the one reviewed.
cmp -s "$DEPS/package-lock.json" <(git -C "$REPO" show "$commit:package-lock.json") || {
  echo "DEPS lockfile does not match $commit's package-lock.json: $DEPS" >&2
  exit 3
}
L=$R/$lane
DRIVER=$(dirname "$(readlink -f "$0")")
# npm's own root (npm-packlist, @npmcli/arborist), under /nix so the sandbox sees it.
NPMROOT=$(readlink -f /run/current-system/sw/bin/npm | sed 's#/bin/npm-cli.js$##')
test -d "$NPMROOT/node_modules/npm-packlist"
mkdir -m 700 "$L"            # fails if the lane already exists: fresh root only
mkdir -m 700 "$L/source" "$L/tmp" "$L/home" "$L/home/cache"
exec > "$L/driver.log" 2>&1
set -x
full=$(git -C "$REPO" rev-parse --verify "$commit^{commit}")
short=$(git -C "$REPO" rev-parse --short "$full")
printf '%s\n' "$full" > "$L/commit.txt"
git -C "$REPO" archive --format=tar "$full" | tar -x -C "$L/source"
cp -a "$DEPS/node_modules" "$L/source/node_modules"
B=/nix/store/lqndphylsxqwbwm804n473pb4sqb98sh-bubblewrap-0.11.2/bin/bwrap
S=$L/source
args=(--unshare-user --uid 0 --gid 0 --unshare-net --clearenv --tmpfs / --ro-bind /nix /nix
  --dir /home --dir /home/hal --dir "$R" --bind "$L" "$L" --ro-bind "$DRIVER" "$DRIVER"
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
# Seed the opencode-plugin dist built from this same commit by deps-prep.sh:
# the sandbox has no network for the plugin's separate npm install.
test ! -e "$S/@omniroute/opencode-plugin/dist"
cp -a "$DEPS/@omniroute/opencode-plugin/dist" "$S/@omniroute/opencode-plugin/dist"
(cd "$DEPS" && sha256sum @omniroute/opencode-plugin/dist/*) > "$L/plugin-dist-seed.sha256"
(cd "$S" && sha256sum -c "$L/plugin-dist-seed.sha256") > "$L/plugin-dist-seed.check" 2>&1
step build_cli /run/current-system/sw/bin/npm run build:cli
step write_build_sha /run/current-system/sw/bin/node scripts/build/write-build-sha.mjs
test "$(cat "$S/dist/BUILD_SHA")" = "$short"
# The shipped file list, from npm's own npm-packlist (what `npm pack` uses) without building
# the tarball: `npm pack --dry-run` gzips the whole tree just to list it (about 6 minutes).
step pack_list /run/current-system/sw/bin/node "$DRIVER/pack-files.cjs" "$NPMROOT"
printf 'lane_complete=1\n' >> "$L/result.txt"
