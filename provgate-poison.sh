#!/run/current-system/sw/bin/bash
# Prove the candidate provenance gate REJECTS planted credentials, one per permissive class.
# Each poison must (a) raise the scanner's finding count and (b) make the gate fail.
set -u
C=/home/hal/omniroute-safety-stop-release-20261101/nixos-candidate4/omniroute/verify-secret-provenance.py
GL=/nix/store/dmi3zxbmff31nb0j6y24wi2055k7ahsw-gitleaks-8.30.1/bin/gitleaks
TGZ=/nix/store/3pwlwi21fkhnd7bkzv63l556v1fkpx4d-omniroute-3.8.52.tgz
NEW=/cloud/hermes-dev/artifacts/omniroute/3.8.53-custom-cff329b5-x86_64-public-manifests-20261102-01
OUT=/home/hal/omniroute-live-release-20261102/provgate-poison-a2.txt
P=/home/hal/omniroute-live-release-20261102/poisoned-release
: > "$OUT"
rnd() { head -c 200 /dev/urandom | base64 | tr -dc "$1" | head -c "$2"; }
count() { "$GL" dir "$1" --no-banner --redact --report-format=json --report-path=- --timeout=1700 2>/dev/null | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'; }
rm -rf "$P"; cp -a "$NEW" "$P"; chmod -R u+w "$P"
CHUNK="$P/dist/.build/next/server/chunks/_0-r_g2ld0o0h7._.js"   # scanned: holds existing findings
SSR=$(find "$P"/dist/.build/next/server/chunks/ssr -maxdepth 1 -name "*.js" -print -quit)
MITM=$(find "$P"/dist/src/mitm -maxdepth 1 -name "chunk-*.js" -print -quit)
PROPS="$P/dist/.build/next/server/preview-props.json"
declare -A POISON
POISON[github-pat-in-turbopack-chunk]="$CHUNK|const t=\"ghp_$(rnd 'A-Za-z0-9' 36)\";"
POISON[github-pat-in-ssr-chunk]="$SSR|const t=\"ghp_$(rnd 'A-Za-z0-9' 36)\";"
POISON[aws-key-in-esbuild-chunk]="$MITM|const k=\"AKIA$(rnd 'A-Z2-7' 16)\";"
POISON[pem-with-body-in-chunk]="$CHUNK|const k=\"-----BEGIN PRIVATE KEY-----\\\\n$(rnd 'A-Za-z0-9+/' 64)\\\\n$(rnd 'A-Za-z0-9+/' 64)\\\\n-----END PRIVATE KEY-----\";"
POISON[minified-assignment-private-member]="$CHUNK|var api_key=\"a=n.$(rnd 'a-zA-Z' 20)\";"
base=$(count "$P"); echo "baseline_findings=$base" >> "$OUT"
for name in "${!POISON[@]}"; do
  spec=${POISON[$name]}; file=${spec%%|*}; line=${spec#*|}
  [ -f "$file" ] || { echo "$name TARGET_MISSING" >> "$OUT"; continue; }
  cp -a "$file" "$file.orig"
  printf '\n%s\n' "$line" >> "$file"
  n=$(count "$P")
  python3 "$C" "$GL" "$P" "$TGZ" >/dev/null 2>&1; rc=$?
  verdict=BAD; [ "$n" -gt "$base" ] && [ "$rc" -ne 0 ] && verdict=REJECTED
  [ "$n" -le "$base" ] && verdict=NOT_DETECTED_BY_SCANNER
  echo "$name findings=$n gate_rc=$rc => $verdict" >> "$OUT"
  mv -f "$file.orig" "$file"
done
# preview-props: a credential-shaped value under a well-formed-looking structure
cp -a "$PROPS" "$PROPS.orig"
python3 - "$PROPS" <<'EOF'
import json,secrets,sys; p=json.load(open(sys.argv[1])); p['apiKey']='ghp_'+secrets.token_urlsafe(27).replace('-','a').replace('_','b')[:36]; json.dump(p,open(sys.argv[1],'w'))
EOF
n=$(count "$P"); python3 "$C" "$GL" "$P" "$TGZ" >/dev/null 2>&1; rc=$?
verdict=BAD; [ "$n" -gt "$base" ] && [ "$rc" -ne 0 ] && verdict=REJECTED; [ "$n" -le "$base" ] && verdict=NOT_DETECTED_BY_SCANNER
echo "extra-key-in-preview-props findings=$n gate_rc=$rc => $verdict" >> "$OUT"
mv -f "$PROPS.orig" "$PROPS"
python3 "$C" "$GL" "$P" "$TGZ" >> "$OUT" 2>&1; echo "restored-copy gate_rc=$?" >> "$OUT"
rm -rf "$P"
