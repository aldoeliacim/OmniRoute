#!/run/current-system/sw/bin/bash
# Run the candidate provenance gate on: new artifact, current production artifact, and a
# deliberately poisoned copy of the new artifact (planted random credential) that must FAIL.
set -u
C=/home/hal/omniroute-safety-stop-release-20261101/nixos-candidate4/omniroute/verify-secret-provenance.py
GL=/nix/store/dmi3zxbmff31nb0j6y24wi2055k7ahsw-gitleaks-8.30.1/bin/gitleaks
TGZ=/nix/store/3pwlwi21fkhnd7bkzv63l556v1fkpx4d-omniroute-3.8.52.tgz
NEW=/cloud/hermes-dev/artifacts/omniroute/3.8.53-custom-cff329b5-x86_64-public-manifests-20261102-01
PROD=/cloud/hermes-dev/artifacts/omniroute/3.8.52-custom-87a44d3b-x86_64-public-manifests-20261102-01
OUT=/home/hal/omniroute-live-release-20261102/provgate-a2.txt
POISON=/home/hal/omniroute-live-release-20261102/poisoned-release
: > "$OUT"
for name in NEW PROD; do
  rel=${!name}
  python3 "$C" "$GL" "$rel" "$TGZ" >> "$OUT" 2>&1; echo "$name rc=$?" >> "$OUT"
done
rm -rf "$POISON"; cp -a --reflink=auto "$NEW" "$POISON"; chmod -R u+w "$POISON"
# A random OpenAI-style key planted into a hashed chunk (the most permissive class).
key="sk-proj-$(head -c 36 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 48)"
f=$(ls "$POISON"/dist/.build/next/server/chunks/*.js | head -1)
printf '\nconst OPENAI_API_KEY="%s";\n' "$key" >> "$f"
python3 "$C" "$GL" "$POISON" "$TGZ" >> "$OUT" 2>&1; echo "POISON rc=$?" >> "$OUT"
rm -rf "$POISON"
