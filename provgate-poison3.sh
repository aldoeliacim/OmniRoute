#!/run/current-system/sw/bin/bash
# Prove a NixOS candidate's secret-provenance gate REJECTS planted credentials, one per
# permissive class. The verifier, scanner, interpreter and anchors are read from the candidate's
# own check derivation, so the proof exercises exactly the gate the system runs (never typed
# store paths: a typed scanner went stale when nixpkgs moved). Each plant is a bubblewrap view
# of the release, read-only, with one planted file bound over its original path: nothing is
# copied or restored, the release cannot be modified, and the probes run in parallel.
# A plant counts only if (a) the scanner flags the planted file more than the original file
# (gitleaks scans files independently, so this is the whole-tree finding count's change) and
# (b) the gate fails, while a control view with the original file bound the same way passes
# (proving the harness itself leaves the gate working).
# Usage: provgate-poison3.sh <nixos-candidate-dir> <release-dir> <out-file>
#        provgate-poison3.sh --key <nixos-candidate-dir>   (prints what the proof depends on)
set -uo pipefail
X="nix --extra-experimental-features nix-command --extra-experimental-features flakes"
B=/nix/store/lqndphylsxqwbwm804n473pb4sqb98sh-bubblewrap-0.11.2/bin/bwrap
SELF=$(readlink -f "$0")
gate_inputs() {  # $1 = candidate dir; prints: python guard gitleaks tgz src
  $X derivation show "path:$1#checks.x86_64-linux.omniroute-secret-provenance" 2>/dev/null \
    | python3 -c '
import json, re, sys
d = json.load(sys.stdin); d = d.get("derivations", d); env = next(iter(d.values()))["env"]
bc = env["buildCommand"]
guard = re.search(r"^export PROVENANCE_GUARD=(\S+)$", bc, re.M).group(1)
gl = re.search(r"^export GITLEAKS=(\S+)$", bc, re.M).group(1)
tgz, src = re.search(r"^python3 \"\$PROVENANCE_GUARD\" \"\$GITLEAKS\" \S+ (\S+) (\S+)$", bc, re.M).groups()
py = next(p for p in env["nativeBuildInputs"].split() if re.search(r"-python3-[0-9.]+$", p)) + "/bin/python3"
print(py, guard, gl, tgz, src)'
}
if [ "${1:-}" = --key ]; then
  read -r PY GUARD GL TGZ SRC < <(gate_inputs "$2") || exit 2
  [ -n "${TGZ:-}" ] || exit 2
  printf 'python=%s\nguard=%s\ngitleaks=%s\nupstream_tgz=%s\nproof_script_sha256=%s\n' \
    "$PY" "$GUARD" "$GL" "$TGZ" "$(sha256sum "$SELF" | cut -d" " -f1)"
  exit 0
fi
NC=$1 NEW=$(readlink -f "$2") OUT=$3
read -r PY GUARD GL TGZ SRC < <(gate_inputs "$NC")
for p in "${PY:-}" "${GUARD:-}" "${GL:-}" "${TGZ:-}" "${SRC:-}"; do
  [ -n "$p" ] && [ -e "$p" ] || { echo "gate inputs not realised (build the gates first): $p" > "$OUT"; exit 2; }
done
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
{ echo "python=$PY"; echo "guard=$GUARD"; echo "gitleaks=$GL"; echo "upstream_tgz=$TGZ"; echo "source=$SRC"; echo "release=$NEW"; } > "$OUT"
rnd() { head -c 200 /dev/urandom | base64 | tr -dc "$1" | head -c "$2"; }
rel() { local f; f=$(find "$NEW/$1" -maxdepth 1 -name "$2" ${3:+"$3"} ${4:+"$4"} -print -quit); [ -n "$f" ] && printf '%s' "${f#"$NEW"/}"; }
CHUNK=$(rel dist/.build/next/server/chunks "*.js" -size +20k)
EXEC=$(rel dist/.build/next/server/chunks "open-sse_executors_*.js")
SSR=$(rel dist/.build/next/server/chunks/ssr "*.js")
MITM=$(rel dist/src/mitm "chunk-*.js")
PROPS=dist/.build/next/server/preview-props.json
declare -A POISON
POISON[github-pat-in-turbopack-chunk]="$CHUNK|const t=\"ghp_$(rnd 'A-Za-z0-9' 36)\";"
POISON[github-pat-in-ssr-chunk]="$SSR|const t=\"ghp_$(rnd 'A-Za-z0-9' 36)\";"
POISON[aws-key-in-esbuild-chunk]="$MITM|const k=\"AKIA$(rnd 'A-Z2-7' 16)\";"
POISON[pem-with-body-in-chunk]="$CHUNK|const k=\"-----BEGIN PRIVATE KEY-----\\\\n$(rnd 'A-Za-z0-9+/' 64)\\\\n$(rnd 'A-Za-z0-9+/' 64)\\\\n-----END PRIVATE KEY-----\";"
POISON[github-pat-in-source-anchored-chunk]="$EXEC|const t=\"ghp_$(rnd 'A-Za-z0-9' 36)\";"
POISON[code-constant-in-source-anchored-chunk]="$EXEC|var q=\"M365_THROTTLED\"===l.code?\"priority_access_exhausted\":\"M365_$(rnd 'A-Z' 10)\"===l.code?\"x\":0;"
declare -A REDRAW
REDRAW[code-constant-in-source-anchored-chunk]='printf "%s" "var q=\"M365_THROTTLED\"===l.code?\"priority_access_exhausted\":\"M365_$(rnd A-Z 10)\"===l.code?\"x\":0;"'
POISON[minified-assignment-private-member]="$CHUNK|var api_key=\"a=n.$(rnd 'a-zA-Z' 20)\";"
# findings gitleaks reports for one file, scanned alone at its own relative path
count() {  # $1 = tree holding exactly one file
  "$GL" dir "$1" --no-banner --redact --report-format=json --report-path=- 2>/dev/null \
    | "$PY" -c 'import json,sys; print(len(json.load(sys.stdin)))'
}
gate() {  # $1 = relative path, $2 = planted file; rc of the gate on the release with that file swapped in
  "$B" --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --unshare-net --unshare-pid --die-with-parent \
    --ro-bind "$2" "$NEW/$1" "$PY" "$GUARD" "$GL" "$NEW" "$TGZ" "$SRC" >/dev/null 2>&1
}
probe() {  # $1 = name, $2 = relative target, $3 = plant line (or "props"), $4 = redraw expression
  local name=$1 relp=$2 line=$3 d="$W/$1" tries=1 base n rc verdict
  [ -n "$relp" ] && [ -f "$NEW/$relp" ] || { echo "$name TARGET_MISSING" > "$d.result"; return; }
  mkdir -p "$d/orig/$(dirname "$relp")" "$d/plant/$(dirname "$relp")"
  cp "$NEW/$relp" "$d/orig/$relp"; base=$(count "$d/orig")
  while :; do
    if [ "$line" = props ]; then
      "$PY" - "$NEW/$relp" "$d/plant/$relp" <<'EOF'
import json, secrets, sys
p = json.load(open(sys.argv[1]))
p['apiKey'] = 'ghp_' + secrets.token_urlsafe(27).replace('-', 'a').replace('_', 'b')[:36]
json.dump(p, open(sys.argv[2], 'w'))
EOF
    else
      cp "$NEW/$relp" "$d/plant/$relp"; printf '\n%s\n' "$line" >> "$d/plant/$relp"
    fi
    n=$(count "$d/plant")
    [ "$n" -gt "$base" ] || [ -z "$4" ] || [ "$tries" -ge 50 ] && break
    line=$(eval "$4"); tries=$((tries + 1))
  done
  gate "$relp" "$d/plant/$relp"; rc=$?
  verdict=BAD; [ "$n" -gt "$base" ] && [ "$rc" -ne 0 ] && verdict=REJECTED
  [ "$n" -le "$base" ] && verdict=NOT_DETECTED_BY_SCANNER
  echo "$name file_findings=$base->$n gate_rc=$rc draws=$tries => $verdict" > "$d.result"
}
for name in "${!POISON[@]}"; do
  spec=${POISON[$name]}
  probe "$name" "${spec%%|*}" "${spec#*|}" "${REDRAW[$name]:-}" &
done
probe extra-key-in-preview-props "$PROPS" props "" &
# Control: the same view with the original file bound over the same path must PASS the gate.
# Without it, a view that breaks the verifier would make every plant look rejected.
control() {
  local d="$W/control" rc
  mkdir -p "$d/$(dirname "$CHUNK")"; cp "$NEW/$CHUNK" "$d/$CHUNK"
  gate "$CHUNK" "$d/$CHUNK"; rc=$?
  echo "control-unmodified-file-in-view gate_rc=$rc => $([ $rc -eq 0 ] && echo ACCEPTED || echo BROKEN_HARNESS)" > "$W/control.result"
}
control &
wait
failed=0
for r in $(ls "$W"/*.result | sort); do
  cat "$r" >> "$OUT"; grep -q -E '=> (REJECTED|ACCEPTED)$' "$r" || failed=1
done
[ "$(ls "$W"/*.result | wc -l)" -eq $(( ${#POISON[@]} + 2 )) ] || failed=1
# Fail closed: the proof only counts when every plant was detected and rejected.
echo "poison_proof=$([ $failed -eq 0 ] && echo pass || echo FAIL)" >> "$OUT"
exit $failed
