#!/usr/bin/env bash
# Inner driver: runs INSIDE an isolated network namespace. Usage: inner2.sh <release-root> <state-dir>
set -uo pipefail
REL=$1 ST=$2
E2=/home/hal/omniroute-safety-stop-release-20261101-driver/e2e2
WT=/home/hal/projects/OmniRoute/.claude/worktrees/safety-stop-terminal-20261101
UP=28611 PORT=23201
export PATH=/run/current-system/sw/bin
ip link set lo up 2>/dev/null || true
python3 "$E2/fake-capture.py" $UP "$ST/captured" & up=$!
mkdir -p "$ST/data"
( cd "$WT" && DATA_DIR="$ST/data" HOME="$ST/data" DISABLE_SQLITE_AUTO_BACKUP=true \
  node --import tsx "$WT/.probe/seed2.ts" "http://127.0.0.1:$UP" "$E2/prod-compression-settings.json" ) > "$ST/seed.log" 2>&1
echo "seed_rc=$?" >> "$ST/result.txt"
export DATA_DIR="$ST/data" HOME="$ST/data" OMNIROUTE_SERVER_HOST=127.0.0.1 OMNIROUTE_READY_TIMEOUT_MS=180000 \
  DB_HEALTHCHECK_STARTUP_DEFERRED_ENABLED=true OMNIROUTE_DISABLE_CONVERSATION_TRACKING=true
node "$REL/bin/omniroute.mjs" serve --no-open --port $PORT > "$ST/server.log" 2>&1 & srv=$!
trap 'kill $srv $up 2>/dev/null; wait $srv $up 2>/dev/null' EXIT
for _ in $(seq 1 180); do curl -fsS "http://127.0.0.1:$PORT/api/health/ping" > "$ST/health.json" 2>/dev/null && break; kill -0 $srv || break; sleep 1; done
test -s "$ST/health.json" && echo "health=pass" >> "$ST/result.txt" || { echo "health=fail" >> "$ST/result.txt"; exit 1; }

# One agent turn with a past tool result: <rows> unique lines, so dedup/rtk have nothing to remove.
send() {
  local name=$1 rows=$2
  python3 - "$rows" > "$ST/$name.request.json" <<'PY'
import json, sys
rows = int(sys.argv[1])
tool = "\n".join(f"row {i}: value-{(i * 7919) % 104729}" for i in range(rows))
print(json.dumps({
    "model": "capture/capture", "stream": False,
    "messages": [
        {"role": "user", "content": "read the table"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": tool},
        {"role": "assistant", "content": "read it"},
        {"role": "user", "content": "what is in the last row?"},
    ],
}))
PY
  local before; before=$(ls "$ST/captured" 2>/dev/null | wc -l)
  curl -sS -o "$ST/$name.response.json" -w '%{http_code}' "http://127.0.0.1:$PORT/v1/chat/completions" \
    -H 'content-type: application/json' --data-binary @"$ST/$name.request.json" > "$ST/$name.status"
  local after; after=$(ls "$ST/captured" | wc -l)
  python3 - "$ST/$name.request.json" "$ST/captured/$after.json" "$name" "$(cat "$ST/$name.status")" "$((after - before))" >> "$ST/result.txt" <<'PY'
import json, sys
req, cap, name, status, calls = sys.argv[1:6]
sent = [m for m in json.load(open(req))["messages"] if m["role"] == "tool"][0]["content"]
try:
    got = [m for m in json.load(open(cap))["messages"] if m["role"] == "tool"][0]["content"]
except Exception as exc:  # noqa: BLE001 - report, never crash the driver
    print(f"{name}: status={status} upstream_calls={calls} capture_error={type(exc).__name__}")
    raise SystemExit(0)
print(f"{name}: status={status} upstream_calls={calls} tool_chars_sent={len(sent)} tool_chars_upstream={len(got)} "
      f"identical={got == sent} truncated_marker={got.endswith('...[truncated]')}")
PY
}
send fits 400          # ~10k chars: far inside the window, above lite's 2,000-char cap
send overflow 24000    # ~640k chars: over a 128k-token window
echo "e2e_complete=1" >> "$ST/result.txt"
