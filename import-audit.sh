#!/run/current-system/sw/bin/bash
# Press "Import from /models" for every active connection, against a SANDBOX server:
# the live production package on a COPY of a production DB backup, port 20197.
# Production state is never touched; discovery writes land in the copy.
# Usage (root): import-audit.sh <db-backup-dir> <out.jsonl>
set -u
BK=$1; OUT=$2
U=/etc/systemd/system
PKG=$(grep -o -E '/nix/store/[a-z0-9]{32}-omniroute-custom-[0-9][0-9.]*-x86_64' $U/omniroute.service | head -1)
NODE=$(grep -E '^ExecStart=' $U/omniroute.service | awk '{print $1}' | sed 's/^ExecStart=//')
NEXT=$PKG/dist/.build/next
[ -n "$PKG" ] && [ -e "$PKG/bin/omniroute.mjs" ] && [ -x "$NODE" ] || { echo "inputs missing"; exit 1; }
RS=/var/lib/omniroute-import-audit; RC=/var/cache/omniroute-import-audit
rm -rf "$RS" "$RC"; install -d -o omniroute -g omniroute -m 0700 "$RS" "$RC"
cp -a "$BK/storage.sqlite" "$RS/storage.sqlite"; [ -e "$BK/.env" ] && cp -a "$BK/.env" "$RS/.env"
chown omniroute:omniroute "$RS"/*
ENVS=()
while IFS= read -r line; do ENVS+=(-p "$line"); done < <(grep -E '^Environment=' $U/omniroute.service | grep -v -E 'DATA_DIR=|HOME=|PORT=')
: > "$OUT"; chown hal "$OUT"
systemd-run --wait --collect --quiet --pipe -p User=omniroute -p Group=omniroute -p UMask=0077 -p PrivateTmp=yes \
  -p ProtectSystem=strict -p ProtectHome=yes -p "ReadWritePaths=$RS $RC" \
  -p "BindReadOnlyPaths=/run/omniroute-next/prerender-manifest.json:$NEXT/prerender-manifest.json" \
  -p "BindReadOnlyPaths=-/run/omniroute-next/preview-props.json:$NEXT/server/preview-props.json" \
  -p "BindPaths=$RC:$NEXT/server/route-cache" -p EnvironmentFile=/etc/omniroute/environment \
  -p "Environment=HOME=$RS" -p "Environment=DATA_DIR=$RS" -p "Environment=PORT=20197" "${ENVS[@]}" \
  -p "WorkingDirectory=$PKG" -p RuntimeMaxSec=3000 \
  /run/current-system/sw/bin/bash -c "
    $NODE $PKG/bin/omniroute.mjs serve --no-open --port 20197 > $RS/server.log 2>&1 &
    pid=\$!
    for i in \$(seq 1 120); do
      [ \"\$(/run/current-system/sw/bin/curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:20197/api/health)\" = 200 ] && break; sleep 1
    done
    $NODE --input-type=module - <<'EOF'
import { getCliToken, CLI_TOKEN_HEADER } from '$PKG/bin/cli/utils/cliToken.mjs';
import { DatabaseSync } from 'node:sqlite';
const db = new DatabaseSync('$RS/storage.sqlite', { readOnly: true });
const conns = db.prepare('select id, provider from provider_connections where is_active = 1 order by provider').all();
const token = await getCliToken();
for (const c of conns) {
  const t0 = Date.now(); let rec = { provider: c.provider };
  try {
    const r = await fetch('http://127.0.0.1:20197/api/providers/' + c.id + '/models?refresh=true',
      { headers: { [CLI_TOKEN_HEADER]: token }, signal: AbortSignal.timeout(90000) });
    const d = await r.json().catch(() => ({}));
    rec = { ...rec, http: r.status, source: d.source ?? null, warning: d.warning ?? null,
            degraded: d.degraded ?? null, cause: d.degradedCause ?? d.cause ?? null,
            count: Array.isArray(d.models) ? d.models.length : null,
            ids: Array.isArray(d.models) ? d.models.map((m) => m.id ?? m.name ?? m.model).slice(0, 400) : [],
            error: typeof d.error === 'string' ? d.error.slice(0, 160) : (d.error?.message ?? null) };
  } catch (e) { rec = { ...rec, http: 0, error: String(e).slice(0, 160) }; }
  rec.ms = Date.now() - t0;
  console.log(JSON.stringify(rec));
}
EOF
    kill -TERM \$pid; wait \$pid" >> "$OUT" 2>&1
echo "audit_unit_rc=$?"
rm -rf "$RS" "$RC"
[ -e "$RS" ] || [ -e "$RC" ] && echo "cleanup=FAILED" || echo "cleanup=done"
