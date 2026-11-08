#!/run/current-system/sw/bin/bash
# Rehearse the cff329b5 start path WITHOUT touching production state or ports:
#  1. the new renderer (real key file) into a rehearsal runtime dir
#  2. the new unit's preflights inside the same bind-mount layout, as the service user
#  3. the 3.8.53 server itself on a COPY of the production DB backup, no network, port 20199
# Usage (root): start-rehearsal.sh <system-path> <db-backup-dir>
set -u
S=$1; BK=$2
U=$S/etc/systemd/system
OUT=/home/hal/omniroute-live-release-20261102/start-rehearsal.txt
: > "$OUT"; chown hal "$OUT"
RUN=/run/omniroute-next-rehearsal
RS=/var/lib/omniroute-rehearsal-cff329b5
RC=/var/cache/omniroute-rehearsal-cff329b5
# Version-agnostic: the package name carries the OmniRoute version, which changes every rebase.
PKG=$(grep -o -E '/nix/store/[a-z0-9]{32}-omniroute-custom-[0-9][0-9.]*-x86_64' $U/omniroute.service | head -1)
NEXT=$PKG/dist/.build/next
RENDER=$(grep -E '^ExecStart=' $U/omniroute-private-next.service | sed -E 's/^ExecStart=//; s#--out /run/omniroute-next#--out '"$RUN"'#')
ACTION=$(grep -E '^ExecStartPre=.*check-next-action-key' $U/omniroute.service | sed 's/^ExecStartPre=//')
PREFLIGHT=$(grep -o -E '/nix/store/[a-z0-9]{32}-omniroute-preview-preflight' $U/omniroute.service | head -1)
NODE=$(grep -E '^ExecStart=' $U/omniroute.service | awk '{print $1}' | sed 's/^ExecStart=//')
# Every input comes from the candidate's units; a pattern that stops matching must abort the
# rehearsal with a reason, never run it against an empty path.
for v in PKG NEXT RENDER ACTION PREFLIGHT NODE; do
  [ -n "${!v}" ] || { echo "rehearsal=FAILED input $v not found in $U"; echo rehearsal_complete=0; } >> "$OUT"
done
for f in "$PKG/bin/omniroute.mjs" "$NEXT/prerender-manifest.json" "$PREFLIGHT" "$NODE"; do
  [ -e "$f" ] || { echo "rehearsal=FAILED missing $f"; echo rehearsal_complete=0; } >> "$OUT"
done
grep -q '^rehearsal=FAILED' "$OUT" && exit 1
ENVS=()
while IFS= read -r line; do ENVS+=(-p "$line"); done < <(grep -E '^Environment=' $U/omniroute.service | grep -v -E 'DATA_DIR=|HOME=')

# 1. render
rm -rf "$RUN"; install -d -o root -g omniroute -m 0750 "$RUN"
systemd-run --wait --collect --quiet --pipe -p User=root -p Group=omniroute -p UMask=0027 -p PrivateNetwork=yes \
  /run/current-system/sw/bin/bash -c "$RENDER" >> "$OUT" 2>&1; echo "render_rc=$?" >> "$OUT"
stat -c '%U:%G %a %n' "$RUN"/* >> "$OUT"

# 2. preflights in the unit's bind layout, as the service user
BINDS=(-p "BindReadOnlyPaths=$RUN/prerender-manifest.json:$NEXT/prerender-manifest.json"
       -p "BindReadOnlyPaths=-$RUN/preview-props.json:$NEXT/server/preview-props.json")
systemd-run --wait --collect --quiet --pipe -p User=omniroute -p Group=omniroute -p PrivateNetwork=yes "${BINDS[@]}" \
  -p EnvironmentFile=/etc/omniroute/environment \
  /run/current-system/sw/bin/bash -c "$ACTION && $PREFLIGHT && echo preflights=pass" >> "$OUT" 2>&1; echo "preflight_rc=$?" >> "$OUT"
# runtime view must be private (hash-compare only, never print values)
systemd-run --wait --collect --quiet --pipe -p User=omniroute -p Group=omniroute "${BINDS[@]}" \
  /run/current-system/sw/bin/bash -c "/run/current-system/sw/bin/cmp -s $NEXT/server/preview-props.json $RUN/preview-props.json && echo runtime_props_are_private=yes || echo runtime_props_are_private=NO" >> "$OUT" 2>&1

# 3. server start on a COPY of the production backup
rm -rf "$RS" "$RC"; install -d -o omniroute -g omniroute -m 0700 "$RS" "$RC"
cp -a "$BK/storage.sqlite" "$RS/storage.sqlite"; [ -e "$BK/.env" ] && cp -a "$BK/.env" "$RS/.env"
chown omniroute:omniroute "$RS"/*
systemd-run --wait --collect --quiet --pipe -p User=omniroute -p Group=omniroute -p UMask=0077 -p PrivateNetwork=yes -p PrivateTmp=yes \
  -p ProtectSystem=strict -p ProtectHome=yes -p "ReadWritePaths=$RS $RC" "${BINDS[@]}" \
  -p "BindPaths=$RC:$NEXT/server/route-cache" -p EnvironmentFile=/etc/omniroute/environment \
  -p "Environment=HOME=$RS" -p "Environment=DATA_DIR=$RS" "${ENVS[@]}" -p "WorkingDirectory=$PKG" -p RuntimeMaxSec=420 \
  /run/current-system/sw/bin/bash -c "
    $NODE $PKG/bin/omniroute.mjs serve --no-open --port 20199 > $RS/server.log 2>&1 &
    pid=\$!
    for i in \$(seq 1 300); do
      code=\$(/run/current-system/sw/bin/curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:20199/api/health)
      [ \"\$code\" = 200 ] && break; sleep 1
    done
    echo health=\$code after_s=\$i
    P=http://127.0.0.1:20199/api/discovery/results
    probe() { /run/current-system/sw/bin/curl -s -o /dev/null -w '%{http_code}' --max-time 5 \"\$@\" \$P; }
    echo localonly_direct_loopback=\$(probe)
    echo localonly_private_client_via_proxy=\$(probe -H 'X-Forwarded-For: 100.64.0.21')
    echo localonly_public_client_via_proxy=\$(probe -H 'X-Forwarded-For: 203.0.113.9')
    echo localonly_spoofed_left_entry=\$(probe -H 'X-Forwarded-For: 10.0.0.5, 203.0.113.9')
    echo localonly_loopback_only_chain=\$(probe -H 'X-Forwarded-For: 127.0.0.1')
    echo localonly_cloudflare_tunnel=\$(probe -H 'X-Forwarded-For: 100.64.0.21' -H 'CF-Connecting-IP: 198.51.100.4')
    kill -TERM \$pid; wait \$pid; echo server_exit=\$?" >> "$OUT" 2>&1
echo "server_unit_rc=$?" >> "$OUT"
/run/current-system/sw/bin/python3 -c "
import sqlite3; c=sqlite3.connect('file:$RS/storage.sqlite?mode=ro', uri=True)
v=sorted(int(r[0]) for r in c.execute('select version from _omniroute_migrations'))
print('rehearsal_db migrations_applied', len(v), 'max', v[-1], 'integrity', c.execute('pragma integrity_check').fetchone()[0])" >> "$OUT" 2>&1
grep -a -i -E 'error|fail|migrat' "$RS/server.log" | grep -v -i -E 'no error|0 fail' | cut -c1-200 | head -12 >> "$OUT"
# Results are recorded: drop the production-DB copy, its cache and the rendered private Next
# keys, so a rehearsal never leaves sensitive state behind (the next run recreates all three).
rm -rf "$RS" "$RC" "$RUN"
[ -e "$RS" ] || [ -e "$RC" ] || [ -e "$RUN" ] && echo rehearsal_cleanup=FAILED >> "$OUT" || echo rehearsal_cleanup=done >> "$OUT"
echo rehearsal_complete=1 >> "$OUT"
