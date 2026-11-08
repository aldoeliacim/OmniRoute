#!/run/current-system/sw/bin/bash
# Prove the candidate provenance gate REJECTS planted credentials, one per permissive class,
# run exactly as the flake check runs it (npm tarball + public source-tree anchors).
# Usage: C=<verifier.py> TGZ=<tgz> SRC=<source anchor> NEW=<release> OUT=<file> provgate-poison2.sh
# Each poison must (a) raise the scanner's finding count and (b) make the gate fail.
set -u
C=${C:?verifier .py of the candidate}
GL=/nix/store/dmi3zxbmff31nb0j6y24wi2055k7ahsw-gitleaks-8.30.1/bin/gitleaks
TGZ=${TGZ:?published npm tarball anchor}
SRC=${SRC:?public source-tree anchor}
NEW=${NEW:?release artifact}
OUT=${OUT:?result file}
P=${P:-/home/hal/omniroute-live-release-20261102/poisoned-release}
: > "$OUT"
rnd() { head -c 200 /dev/urandom | base64 | tr -dc "$1" | head -c "$2"; }
count() { "$GL" dir "$1" --no-banner --redact --report-format=json --report-path=- --timeout=1700 2>/dev/null | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'; }
rm -rf "$P"; cp -a "$NEW" "$P"; chmod -R u+w "$P"
CHUNK=$(find "$P"/dist/.build/next/server/chunks -maxdepth 1 -name "*.js" -size +20k -print -quit)
EXEC=$(find "$P"/dist/.build/next/server/chunks -maxdepth 1 -name "open-sse_executors_*.js" -print -quit)
SSR=$(find "$P"/dist/.build/next/server/chunks/ssr -maxdepth 1 -name "*.js" -print -quit)
MITM=$(find "$P"/dist/src/mitm -maxdepth 1 -name "chunk-*.js" -print -quit)
PROPS="$P/dist/.build/next/server/preview-props.json"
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
# A random draw is only a valid probe if the scanner flags it on its own:
# gitleaks' generic-api-key rule is entropy-gated, so roughly 1 draw in 5 of
# the code-constant line is invisible to it, and an invisible plant tests
# nothing. Redraw until the line is detectable in isolation, so every case
# exercises the gate instead of silently skipping it.
detectable() {  # $1 = target file (for its name), $2 = line; prints 1 if flagged alone
  local d; d=$(mktemp -d); printf '%s\n' "$2" > "$d/$(basename "$1")"
  "$GL" dir "$d" --no-banner --report-format=json --report-path=- 2>/dev/null \
    | python3 -c 'import json,sys; print(1 if json.load(sys.stdin) else 0)'; rm -rf "$d"; }
failed=0
base=$(count "$P"); echo "baseline_findings=$base" >> "$OUT"
for name in "${!POISON[@]}"; do
  spec=${POISON[$name]}; file=${spec%%|*}; line=${spec#*|}
  [ -f "$file" ] || { echo "$name TARGET_MISSING" >> "$OUT"; failed=1; continue; }
  tries=1
  while [ -n "${REDRAW[$name]:-}" ] && [ "$(detectable "$file" "$line")" != 1 ] && [ $tries -lt 50 ]; do
    line=$(eval "${REDRAW[$name]}"); tries=$((tries+1)); done
  cp -a "$file" "$file.orig"
  printf '\n%s\n' "$line" >> "$file"
  n=$(count "$P")
  python3 "$C" "$GL" "$P" "$TGZ" "$SRC" >/dev/null 2>&1; rc=$?
  verdict=BAD; [ "$n" -gt "$base" ] && [ "$rc" -ne 0 ] && verdict=REJECTED
  [ "$n" -le "$base" ] && verdict=NOT_DETECTED_BY_SCANNER
  echo "$name findings=$n gate_rc=$rc draws=$tries => $verdict" >> "$OUT"
  [ "$verdict" = REJECTED ] || failed=1
  mv -f "$file.orig" "$file"
done
# preview-props: a credential-shaped value under a well-formed-looking structure
cp -a "$PROPS" "$PROPS.orig"
python3 - "$PROPS" <<'EOF'
import json,secrets,sys; p=json.load(open(sys.argv[1])); p['apiKey']='ghp_'+secrets.token_urlsafe(27).replace('-','a').replace('_','b')[:36]; json.dump(p,open(sys.argv[1],'w'))
EOF
n=$(count "$P"); python3 "$C" "$GL" "$P" "$TGZ" "$SRC" >/dev/null 2>&1; rc=$?
verdict=BAD; [ "$n" -gt "$base" ] && [ "$rc" -ne 0 ] && verdict=REJECTED; [ "$n" -le "$base" ] && verdict=NOT_DETECTED_BY_SCANNER
echo "extra-key-in-preview-props findings=$n gate_rc=$rc => $verdict" >> "$OUT"
[ "$verdict" = REJECTED ] || failed=1
mv -f "$PROPS.orig" "$PROPS"
python3 "$C" "$GL" "$P" "$TGZ" "$SRC" >> "$OUT" 2>&1; rrc=$?; echo "restored-copy gate_rc=$rrc" >> "$OUT"
[ "$rrc" -eq 0 ] || failed=1
rm -rf "$P"
# Fail closed: the proof only counts when every plant was rejected and the
# restored copy is accepted again.
echo "poison_proof=$([ $failed -eq 0 ] && echo pass || echo FAIL)" >> "$OUT"
exit $failed
