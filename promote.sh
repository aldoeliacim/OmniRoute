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
#   NBASE   /etc/nixos main commit the candidate is based on (main must still be it)
#   TWIN    public twin branch on the fork (must equal CAND)
#   DEPS    dependency closure for CAND's lockfile      NIXMSG text for the NixOS commit
#   ATT     release attempt (default 01)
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

# 5. gates, all six at once
bash "$D/gates3.sh" "$LANE-$T" "$NC" > "$S/gates.log" 2>&1
RR=$WD/gates-$LANE-$T/result.txt; step "gates: $(tr '\n' ' ' < "$RR")"
python3 -c "import sys;kv=dict(l.strip().split('=',1) for l in open(sys.argv[1]) if '=' in l);c=[v for k,v in kv.items() if k.startswith('omniroute-')];sys.exit(0 if len(c)==6 and all(v=='0' for v in c) and kv.get('gates_complete')=='1' else 1)" "$RR" \
  || stop "gates not green"

# 6. poison proof, keyed by everything that decides the gate's verdict on a plant: the
#    verifier, scanner, interpreter, upstream archive, this proof's script and the lockfile
#    (bundler layout). Plants are random values that occur in no public anchor, so the
#    candidate's own code and source tree do not change the outcome.
KEYTXT=$(bash "$D/provgate-poison3.sh" --key "$NC") || stop "poison key"
KEY=$( { echo "$KEYTXT"; git -C "$REPO" show "$CAND:package-lock.json" | sha256sum; } | sha256sum | cut -c1-32)
PC=$RL/poison-proofs; mkdir -p -m 700 "$PC"
if grep -qx 'poison_proof=pass' "$PC/$KEY.txt" 2>/dev/null; then
  step "poison proof: pass, cached for key $KEY ($(stat -c %y "$PC/$KEY.txt" | cut -c1-16))"
else
  bash "$D/provgate-poison3.sh" "$NC" "$A" "$S/poison.txt" > "$S/poison.log" 2>&1
  grep -E '=> |poison_proof' "$S/poison.txt" | cut -c1-110
  grep -qx 'poison_proof=pass' "$S/poison.txt" || stop "poison proof did not pass"
  { echo "key_inputs:"; echo "$KEYTXT"; echo "lockfile_of=$CAND"; cat "$S/poison.txt"; } > "$PC/$KEY.txt"
  step "poison proof: pass (key $KEY recorded)"
fi

# 7. /etc/nixos fast-forward, guarded
[ "$($G rev-parse main)" = "$(git -C "$NC" rev-parse "$NBASE")" ] || stop "/etc/nixos main moved to $($G log --oneline -1 | cut -c1-80)"
[ -z "$($G status --porcelain)" ] || stop "/etc/nixos dirty"
$G fetch -q "$NC" HEAD && $G merge -q --ff-only FETCH_HEAD || stop "ff failed"
[ "$($G rev-parse HEAD^{tree})" = "$(git -C "$NC" rev-parse HEAD^{tree})" ] || stop "tree differs"
step "ff /etc/nixos -> $($G rev-parse --short HEAD), tree-equal"

# 8. preswitch, then switch only on a passing verdict
sudo -n env CANDIDATE="$NC" bash "$D/preswitch.sh" "$T" > "$S/preswitch.log" 2>&1; step "preswitch rc=$?"
PRE=/home/hal/.hermes/cache/scratch/preswitch-$T.txt
sudo -n grep -E '^(integrity|preflights|health|localonly|rehearsal_db|rehearsal_verdict|preswitch_complete)' "$PRE" | cut -c1-120 | tr '\n' ' '; echo
sudo -n grep -qx 'rehearsal_verdict=pass' "$PRE" || stop "no passing rehearsal verdict"
SYS=$(sudo -n sed -n 's/^system=//p' "$PRE")
[ "$($G rev-parse main)" = "$(git -C "$NC" rev-parse HEAD)" ] && [ -z "$($G status --porcelain)" ] || stop "/etc/nixos changed before switch"
sudo -n bash "$D/switch.sh" "$T" "$SYS" > "$S/switch.log" 2>&1; step "switch rc=$?"
sudo -n grep -E '^(previous|next|switch_to_configuration_rc|healthy|switch)=?' "$S/switch.log" | cut -c1-160
step "omniroute $(systemctl is-active omniroute.service), health $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:20128/api/health), failed units $(systemctl --failed --no-legend --plain | wc -l)"
step "chain complete"
