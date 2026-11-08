#!/usr/bin/env bash
# Inner driver: runs INSIDE an isolated network namespace. Usage: inner.sh <release-root> <state-dir>
set -uo pipefail
REL=$1 ST=$2
E=/home/hal/omniroute-safety-stop-release-20261101-driver/e2e
WT=/home/hal/projects/OmniRoute/.claude/worktrees/safety-stop-terminal-20261101
CODEX=/home/hal/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex
UP=28601 PORT=23191
export PATH=/run/current-system/sw/bin
ip link set lo up 2>/dev/null || true
python3 "$E/fake-upstream.py" $UP "$ST/upstream-count.txt" & up=$!
mkdir -p "$ST/data" "$ST/codex-home"
: > "$ST/upstream-count.txt"
( cd "$WT" && DATA_DIR="$ST/data" HOME="$ST/data" DISABLE_SQLITE_AUTO_BACKUP=true node --import tsx "$WT/.probe/seed.ts" "http://127.0.0.1:$UP" ) > "$ST/seed.log" 2>&1
echo "seed_rc=$?" >> "$ST/result.txt"
export DATA_DIR="$ST/data" HOME="$ST/data" OMNIROUTE_SERVER_HOST=127.0.0.1 OMNIROUTE_READY_TIMEOUT_MS=180000 \
  DB_HEALTHCHECK_STARTUP_DEFERRED_ENABLED=true OMNIROUTE_DISABLE_CONVERSATION_TRACKING=true PROVIDER_SAFETY_STOPS_TERMINAL=true
node "$REL/bin/omniroute.mjs" serve --no-open --port $PORT > "$ST/server.log" 2>&1 & srv=$!
trap 'kill $srv $up 2>/dev/null; wait $srv $up 2>/dev/null' EXIT
for _ in $(seq 1 180); do curl -fsS "http://127.0.0.1:$PORT/api/health/ping" > "$ST/health.json" 2>/dev/null && break; kill -0 $srv || break; sleep 1; done
test -s "$ST/health.json" && echo "health=pass" >> "$ST/result.txt" || { echo "health=fail" >> "$ST/result.txt"; exit 1; }

# Defect 1: combo whose first target streams a 200 with an in-stream safety failure.
: > "$ST/upstream-count.txt"
curl -sS -N -o "$ST/combo.body" -w '%{http_code}' "http://127.0.0.1:$PORT/v1/chat/completions" \
  -H 'content-type: application/json' \
  --data '{"model":"probe-combo","stream":true,"messages":[{"role":"user","content":"synthetic probe"}]}' > "$ST/combo.status"
cp "$ST/upstream-count.txt" "$ST/combo-upstream.txt"
echo "combo_status=$(cat "$ST/combo.status") combo_safety_calls=$(grep -c safety-stream "$ST/combo-upstream.txt") combo_ok_calls=$(grep -c ok-model "$ST/combo-upstream.txt")" >> "$ST/result.txt"

# Defect 2: real Codex CLI, slow 403 safety refusal behind the /v1/responses early keepalive.
: > "$ST/upstream-count.txt"
cat > "$ST/codex-home/config.toml" <<EOF
model = "probe/slow-403"
model_provider = "probe"
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:$PORT/v1"
wire_api = "responses"
env_key = "PROBE_KEY"
EOF
( cd "$ST" && PROBE_KEY=synthetic CODEX_HOME="$ST/codex-home" timeout 240 "$CODEX" exec --skip-git-repo-check --json "say hi" ) > "$ST/codex.jsonl" 2>&1
echo "codex_rc=$?" >> "$ST/result.txt"
cp "$ST/upstream-count.txt" "$ST/codex-upstream.txt"
echo "codex_upstream_calls=$(grep -c slow-403 "$ST/codex-upstream.txt") codex_reconnects=$(grep -c 'Reconnecting' "$ST/codex.jsonl")" >> "$ST/result.txt"
echo "e2e_complete=1" >> "$ST/result.txt"
