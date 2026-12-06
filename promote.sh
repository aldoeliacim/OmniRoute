#!/run/current-system/sw/bin/bash
# OmniRoute promotion of one candidate commit to this host:
#   build -> release -> artifact -> twin -> NixOS bump -> gates -> poison proof ->
#   /etc/nixos fast-forward -> preswitch rehearsal -> switch.
# Stops at the first failed guard and never weakens one. Run it through promote-unit.sh,
# never as a child of an interactive or agent session: session cleanup kills children
# (two promotions died that way on 2026-11-08).
#
# Inputs (environment, all required unless noted):
#   CAND    full candidate commit (OmniRoute repo)      LANE   build lane name (fresh)
#   NC      NixOS candidate clone (its HEAD = NBASE + infra commits, if any)
#   NBASE   /etc/nixos main commit the candidate clone was taken from (main may move on during
#           the chain; steps 7-8 integrate it and re-verify)
#   TWIN    public twin branch on the fork (must equal CAND)
#   DEPS    dependency closure for CAND's lockfile      NIXMSG text for the NixOS commit
#   ATT     release attempt (default 01)
# The historical chain is not an admissible production transaction.  In particular,
# its privileged scripts and public-source authority are not immutable, and its
# rollback/cleanup integration is not qualified.  Do not add an environment bypass:
# replace this stop only together with the independently reviewed end-to-end driver.
printf '%s\n' 'UNQUALIFIED_PROMOTION_DRIVER: promotion disabled; see promotion qualification evidence' >&2
exit 1

set -o pipefail
: "${CAND:?}" "${LANE:?}" "${NC:?}" "${NBASE:?}" "${TWIN:?}" "${DEPS:?}" "${NIXMSG:?}"
ATT=${ATT:-01}
D=$(dirname "$(readlink -f "$0")")
RL=/home/hal/omniroute-live-release-20261102
WD=/home/hal/omniroute-safety-stop-release-20261101
REPO=/home/hal/projects/OmniRoute
S=$RL/promote-$LANE; mkdir -p -m 700 "$S"
X="nix --extra-experimental-features nix-command --extra-experimental-features flakes"
G="sudo -n git -C /etc/nixos -c safe.directory=*"
SHORT8=${CAND:0:8}
step() { echo "[$(date +%H:%M:%S)] $*"; }
stop() { echo "[$(date +%H:%M:%S)] STOP: $*"; exit 1; }
step "promote $SHORT8 lane=$LANE nixos=$NC base=$NBASE"

# 0. build (fresh root, offline); an existing complete lane for this commit is reused
L=$RL/$LANE
if [ -e "$L" ]; then
  [ "$(cat "$L/commit.txt" 2>/dev/null)" = "$CAND" ] || stop "lane $LANE exists for another commit"
else
  step "build $LANE"
  DEPS=$DEPS bash "$D/build-lane3.sh" "$LANE" "$CAND" || stop "build rc=$? ($(tr '\n' ' ' < "$L/result.txt" 2>/dev/null))"
fi
grep -qx 'lane_complete=1' "$L/result.txt" && ! grep -v '^lane_complete=' "$L/result.txt" | grep -qE '=[^0]|=0[0-9]' \
  || stop "build lane $LANE did not complete: $(tr '\n' ' ' < "$L/result.txt")"
step "build ok: $(tr '\n' ' ' < "$L/result.txt")"

# 1. release
RLOG=$RL/$LANE-release-$ATT.log
DEPS=$DEPS NIXOS_CANDIDATE=$NC bash "$D/release-lane3.sh" "$LANE" "$ATT" || stop "release rc=$?: $(tail -3 "$RLOG")"
[ "$(grep -c 'public_manifest_policy=pass' "$RLOG")" -ge 1 ] && grep -q 'release_lane_complete=1' "$RLOG" || stop "no manifest pass / incomplete release"
step "release ok, manifest policy pass x$(grep -c 'public_manifest_policy=pass' "$RLOG")"

# 2. artifact on the NVMe pool (attributes = the tmpfiles rule in omniroute/omniroute.nix)
R=$RL/$LANE-release-$ATT; AD=/var/lib/omniroute-artifacts
A=$AD/3.8.54-custom-$SHORT8-x86_64-public-manifests-$(date +%Y%m%d)-$ATT
sudo -n install -d -o root -g root -m 0755 "$AD" || stop "artifact dir"
sudo -n test -e "$A" && stop "artifact exists: $A"
sudo -n cp -a --reflink=auto "$R" "$A" && sudo -n chown -R root:root "$A" && sudo -n chmod -R u+rwX,go+rX,go-w "$A" || stop "install"
manifest() { sudo -n bash -c "cd '$1' && find . \( -type f -o -type l \) -print0 | LC_ALL=C sort -z | xargs -0 sha256sum" > "$S/$2.sha" 2> "$S/$2.sha.err"; }
manifest "$R" rel & manifest "$A" art & wait
cmp -s "$S/rel.sha" "$S/art.sha" || stop "artifact content differs from the release"
[ "$(grep -vc 'Is a directory' "$S/rel.sha.err")" = 0 ] || stop "unexpected hash errors"
cmp -s <(sudo -n bash -c "cd '$R' && find . -type l -printf '%p -> %l\n' | LC_ALL=C sort") \
       <(sudo -n bash -c "cd '$A' && find . -type l -printf '%p -> %l\n' | LC_ALL=C sort") || stop "symlinks differ"
[ "$(sudo -n find "$A" -xtype l | wc -l)$(sudo -n find "$A" -perm /022 ! -type l | wc -l)$(sudo -n find "$A" ! -user root | wc -l)" = 000 ] \
  || stop "dangling/writable/non-root entries"
step "artifact $A: $(wc -l < "$S/art.sha") files identical, symlinks identical, 0 dangling/writable/non-root"

# 3. twin = candidate; its fixed-output hash is the NAR hash of `git archive` (what GitHub
#    serves), so one fetch both verifies GitHub's tarball and realises the source
REV=$(git -C "$REPO" rev-parse "fork/$TWIN") ; [ "$REV" = "$CAND" ] || stop "twin $TWIN ($REV) != candidate"
TW=$S/twin; rm -rf "$TW"; mkdir "$TW"; git -C "$REPO" archive "$REV" | tar -x -C "$TW"
H=$($X hash path --type sha256 --sri "$TW") || stop "twin hash"
SRC=$($X build --no-link --print-out-paths --impure --expr "let f = builtins.getFlake \"path:$NC\"; p = f.inputs.nixpkgs.legacyPackages.x86_64-linux; in p.fetchFromGitHub { owner = \"aldoeliacim\"; repo = \"OmniRoute\"; rev = \"$REV\"; hash = \"$H\"; }" 2> "$S/twin.err" | tail -1)
[ -d "$SRC" ] || stop "GitHub's tarball does not hash to git archive's tree: $(grep -E 'got:|specified:' "$S/twin.err" | tr '\n' ' ')"
diff -r -q "$TW" "$SRC" > /dev/null || stop "twin tree differs"; rm -rf "$TW"
step "twin hash $H, GitHub tarball == git archive"

# 4. flake bump: exactly 3 lines, the lock moves only omniroute-runtime
cd "$NC" || stop "no $NC"
git merge-base --is-ancestor "$NBASE" HEAD || stop "$NC is not based on $NBASE"
[ -z "$(git status --porcelain)" ] || stop "$NC is dirty"
OLDA=$(grep -A1 'omniroute-runtime = {' flake.nix | grep -oE 'path:[^"]+')
OLDR=$(grep -A3 'publicOmniSource = pkgs.fetchFromGitHub' flake.nix | grep -oE '[0-9a-f]{40}')
OLDH=$(grep -A4 'publicOmniSource = pkgs.fetchFromGitHub' flake.nix | grep -oE 'sha256-[A-Za-z0-9+/=]+')
sed -i "s#$OLDA#path:$A#; s#$OLDR#$REV#; s#$OLDH#$H#" flake.nix
[ "$(git diff --numstat flake.nix | awk '{print $1"/"$2}')" = "3/3" ] || stop "flake.nix diff not 3/3"
$X flake update omniroute-runtime --flake "path:$PWD" > /dev/null 2>&1 || stop "flake update"
extra=$(git diff flake.lock | grep -E '^[-+] ' | grep -v -E 'omniroute|narHash|lastModified|path'); [ -z "$extra" ] || stop "lock changed elsewhere"
git add flake.nix flake.lock
git -c user.name=aldoeliacim -c user.email=github@aldo.pw commit -q -m "nixos: OmniRoute $SHORT8 ($NIXMSG)" || stop "nixos commit"
T=$(git rev-parse --short HEAD); step "nixos commit $T"

# 5-6. verify the NixOS candidate: the six gates at once, then the poison proof (cached by
#      everything that decides the gate's verdict on a plant: verifier, scanner, interpreter,
#      upstream archive, this proof's script and the lockfile; plants are random values absent
#      from every public anchor, so the candidate's own code and source do not change it).
#      Rerun after every sync with /etc/nixos main: unchanged check derivations make it a no-op.
verify_nc() {
  local t; t=$(git -C "$NC" rev-parse --short HEAD)
  bash "$D/gates3.sh" "$LANE-$t" "$NC" > "$S/gates-$t.log" 2>&1
  local rr=$WD/gates-$LANE-$t/result.txt; step "gates @$t: $(tr '\n' ' ' < "$rr")"
  python3 -c "import sys;kv=dict(l.strip().split('=',1) for l in open(sys.argv[1]) if '=' in l);c=[v for k,v in kv.items() if k.startswith('omniroute-')];sys.exit(0 if len(c)==6 and all(v=='0' for v in c) and kv.get('gates_complete')=='1' else 1)" "$rr" \
    || stop "gates not green @$t"
  local keytxt key pc=$RL/poison-proofs
  keytxt=$(bash "$D/provgate-poison3.sh" --key "$NC") || stop "poison key"
  key=$( { echo "$keytxt"; git -C "$REPO" show "$CAND:package-lock.json" | sha256sum; } | sha256sum | cut -c1-32)
  mkdir -p -m 700 "$pc"
  if grep -qx 'poison_proof=pass' "$pc/$key.txt" 2>/dev/null; then
    step "poison proof: pass, cached for key $key ($(stat -c %y "$pc/$key.txt" | cut -c1-16))"
  else
    bash "$D/provgate-poison3.sh" "$NC" "$A" "$S/poison-$t.txt" > "$S/poison-$t.log" 2>&1
    grep -E '=> |poison_proof' "$S/poison-$t.txt" | cut -c1-110
    grep -qx 'poison_proof=pass' "$S/poison-$t.txt" || stop "poison proof did not pass"
    { echo "key_inputs:"; echo "$keytxt"; echo "lockfile_of=$CAND"; cat "$S/poison-$t.txt"; } > "$pc/$key.txt"
    step "poison proof: pass (key $key recorded)"
  fi
}
verify_nc

# 7-8. integrate with /etc/nixos main, rehearse and switch exactly what main is. Other sessions
#      commit to /etc/nixos too: when main moved, bring it into NC (rebasing our own commits
#      only while they are not on main yet, with identical patches), re-verify, and rehearse the
#      resulting commit; switch only if main is still exactly that commit and clean.
OWN=$(git -C "$NC" rev-list --reverse "$NBASE..HEAD")
patches() { for c in "$@"; do git -C "$NC" show "$c" | git patch-id --stable | cut -d' ' -f1; done; }
OWNPATCH=$(patches $OWN)
pull_main() {  # FETCH_HEAD in NC = /etc/nixos main (root-owned repo: transport by bundle)
  local b=$S/main.bundle
  sudo -n git -C /etc/nixos -c safe.directory='*' bundle create "$b" main > /dev/null 2>&1 \
    && sudo -n chown hal "$b" && git -C "$NC" fetch -q "$b" main && rm -f "$b"
}
for attempt in 1 2 3; do
  [ -z "$($G status --porcelain)" ] || stop "/etc/nixos dirty"
  M=$($G rev-parse main)
  if ! { git -C "$NC" cat-file -e "$M^{commit}" 2>/dev/null && git -C "$NC" merge-base --is-ancestor "$M" HEAD; }; then
    pull_main || stop "cannot read /etc/nixos main"
    [ "$(git -C "$NC" rev-parse FETCH_HEAD)" = "$M" ] || { step "main moved while reading it; retrying"; continue; }
    if git -C "$NC" merge-base --is-ancestor HEAD "$M"; then
      git -C "$NC" merge -q --ff-only "$M" || stop "NC fast-forward to main"
      step "main has our commits plus $(git -C "$NC" rev-list --count "ORIG_HEAD..$M") newer: $(git -C "$NC" log --format=%s -1 "$M" | cut -c1-70)"
    else
      git -C "$NC" merge-base --is-ancestor "$NBASE" "$M" || stop "/etc/nixos main rewrote history below $NBASE"
      git -C "$NC" -c user.name=aldoeliacim -c user.email=github@aldo.pw rebase -q "$M" || { git -C "$NC" rebase --abort; stop "our NixOS commits do not apply on main $M"; }
      [ "$(patches $(git -C "$NC" rev-list --reverse "$M..HEAD"))" = "$OWNPATCH" ] || stop "rebased NixOS commits changed"
      step "rebased our NixOS commits onto main $(git -C "$NC" rev-parse --short "$M"), patches identical"
    fi
    verify_nc
  fi
  P=$(git -C "$NC" rev-parse HEAD); T=$(git -C "$NC" rev-parse --short HEAD)
  if [ "$($G rev-parse main)" != "$P" ]; then
    [ "$($G rev-parse main)" = "$M" ] || { step "main moved during verification; retrying"; continue; }
    $G fetch -q "$NC" HEAD && $G merge -q --ff-only FETCH_HEAD || { step "ff lost a race; retrying"; continue; }
  fi
  [ "$($G rev-parse HEAD^{tree})" = "$(git -C "$NC" rev-parse HEAD^{tree})" ] || stop "tree differs"
  step "/etc/nixos main = $T, tree-equal"
  rc=0
  sudo -n /var/lib/omniroute-promotion/root-promotion-gate.py preswitch "$T" "$NC" > "$S/preswitch-$T.log" 2>&1 || rc=$?
  step "preswitch rc=$rc"
  [ "$rc" -eq 0 ] || stop "preswitch rc=$rc"
  PRE=/home/hal/.hermes/cache/scratch/preswitch-$T.txt
  sudo -n grep -E '^(integrity|preflights|health|localonly|rehearsal_db|rehearsal_verdict|preswitch_complete)' "$PRE" | cut -c1-120 | tr '\n' ' '; echo
  sudo -n grep -qx 'rehearsal_verdict=pass' "$PRE" || stop "no passing rehearsal verdict"
  SYS=$(sudo -n sed -n 's/^system=//p' "$PRE")
  if [ "$($G rev-parse main)" != "$P" ] || [ -n "$($G status --porcelain)" ]; then
    step "/etc/nixos changed during the rehearsal ($($G log --oneline -1 | cut -c1-60)); re-integrating"
    continue
  fi
  rc=0
  sudo -n /var/lib/omniroute-promotion/root-promotion-gate.py switch "$T" "$SYS" > "$S/switch-$T.log" 2>&1 || rc=$?
  step "switch rc=$rc"
  [ "$rc" -eq 0 ] || stop "switch rc=$rc"
  sudo -n grep -E '^(previous|next|switch_to_configuration_rc|healthy|switch)=?' "$S/switch-$T.log" | cut -c1-160
  step "omniroute $(systemctl is-active omniroute.service), health $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:20128/api/health), failed units $(systemctl --failed --no-legend --plain | wc -l)"
  step "chain complete"
  exit 0
done
stop "/etc/nixos kept moving: 3 integration attempts"
