#!/run/current-system/sw/bin/bash
# Pre-switch for one candidate: system build, DB backup, start rehearsal. Usage (root): preswitch.sh <tag>
set -u
TAG=$1
C=${CANDIDATE:?set CANDIDATE to the gated nixos candidate directory}
OUT=/home/hal/.hermes/cache/scratch/preswitch-$TAG.txt
: > "$OUT"; chown hal "$OUT"
BUILD_MODE=()
[ "${PRESWITCH_IMPURE:-0}" = 1 ] && BUILD_MODE+=(--impure)
S=$(sudo -u hal nix --extra-experimental-features 'nix-command flakes' build "${BUILD_MODE[@]}" --no-link --print-out-paths "path:$C#nixosConfigurations.huitecoya.config.system.build.toplevel" 2>>"$OUT.err") || { rc=$?; echo "preswitch=FAILED build rc=$rc" >> "$OUT"; exit "$rc"; }
echo "system=$S" >> "$OUT"
[ -n "$S" ] || { echo "preswitch=FAILED build" >> "$OUT"; exit 1; }
B=/var/backups/omniroute/$(date -u +%Y%m%dT%H%M%S)Z-pre-$TAG
echo "backup=$B" >> "$OUT"
(cd / && sudo -u omniroute /run/current-system/sw/bin/python3 - "$B" >> "$OUT" 2>&1) <<'EOF' || { rc=$?; echo "preswitch=FAILED backup rc=$rc" >> "$OUT"; exit "$rc"; }
import os, shutil, sqlite3, sys
b=sys.argv[1]; os.mkdir(b,0o700)
s=sqlite3.connect('file:/var/lib/omniroute/storage.sqlite?mode=ro',uri=True,timeout=30); d=sqlite3.connect(os.path.join(b,'storage.sqlite')); s.backup(d); d.close(); s.close()
os.chmod(os.path.join(b,'storage.sqlite'),0o600)
with sqlite3.connect(os.path.join(b,'storage.sqlite')) as c:
    results = c.execute('pragma integrity_check').fetchall()
if results != [('ok',)]:
    raise RuntimeError('backup integrity check failed')
print('integrity ok')
shutil.copy2('/var/lib/omniroute/.env',os.path.join(b,'.env')); os.chmod(os.path.join(b,'.env'),0o600)
EOF
/run/current-system/sw/bin/bash /home/hal/omniroute-safety-stop-release-20261101-driver/start-rehearsal.sh "$S" "$B" < /dev/null \
  || { rc=$?; echo "preswitch=FAILED rehearsal rc=$rc" >> "$OUT"; exit "$rc"; }
grep -v -E '^root:' /home/hal/omniroute-live-release-20261102/start-rehearsal.txt >> "$OUT"
# The rehearsal ran; whether it passed is judged from its recorded outcome. Only a pass
# completes the preswitch, and switch.sh refuses anything without both lines.
python3 /home/hal/omniroute-safety-stop-release-20261101-driver/rehearsal-verdict.py "$OUT" >> "$OUT" 2>&1 \
  || { echo "preswitch=FAILED rehearsal" >> "$OUT"; exit 1; }
echo preswitch_complete=1 >> "$OUT"
