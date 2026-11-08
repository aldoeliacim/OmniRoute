#!/run/current-system/sw/bin/bash
# Source-anchor proof for the provenance gate: new artifact + current production pass,
# and a random credential planted in a shipped doc / a compiled open-sse file must FAIL.
set -u
V=/home/hal/omniroute-safety-stop-release-20261101/nixos-candidate6/omniroute/verify-secret-provenance.py
GL=/nix/store/dmi3zxbmff31nb0j6y24wi2055k7ahsw-gitleaks-8.30.1/bin/gitleaks
TGZ=/nix/store/3pwlwi21fkhnd7bkzv63l556v1fkpx4d-omniroute-3.8.52.tgz
SRC=$1; NEW=$2; OLD=$3
OUT=/home/hal/.hermes/cache/scratch/provgate-source-proof.txt
: > "$OUT"
for pair in "NEW:$NEW" "PRODUCTION:$OLD"; do
  name=${pair%%:*}; rel=${pair#*:}
  python3 "$V" "$GL" "$rel" "$TGZ" "$SRC" >> "$OUT" 2>&1; echo "$name rc=$?" >> "$OUT"
done
python3 "$V" "$GL" "$NEW" "$TGZ" >> "$OUT" 2>&1; echo "NEW-without-source rc=$? (expected 1)" >> "$OUT"
for target in dist/docs/i18n/zh-CN/docs/guides/USER_GUIDE.md dist/open-sse/mcp-server/server.js; do
  [ -f "$NEW/$target" ] || { echo "POISON $target MISSING-TARGET (proof invalid)" >> "$OUT"; continue; }
  P=$(mktemp -d -p /home/hal/.hermes/cache/scratch poison-XXXX)
  cp -a --reflink=auto "$NEW/." "$P/"; chmod -R u+w "$P"
  KEY="sk-proj-$(head -c 36 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)"
  printf '\nconst OPENAI_API_KEY = "%s";\n' "$KEY" >> "$P/$target"
  grep -qF "$KEY" "$P/$target" || { echo "POISON $target NOT-PLANTED (proof invalid)" >> "$OUT"; continue; }
  python3 "$V" "$GL" "$P" "$TGZ" "$SRC" >> "$OUT" 2>&1; echo "POISON $target rc=$? (expected 1)" >> "$OUT"
  chmod -R u+w "$P"; find "$P" -mindepth 1 -delete; rmdir "$P"
done
grep -E 'rc=|provenance=|invalid' "$OUT"
