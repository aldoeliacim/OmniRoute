#!/usr/bin/env bash
# Prove the flake checks REJECT bad input.
#
# Earlier version of this script reported a false failure: it looked for
# specific words in `nix flake check` output, but nix buffers a failing
# derivation's log and prints a pointer to `nix log` instead. Assert on the
# EXIT CODE of the individual check build - that is the thing the gate
# actually keys on.
set -u
cd /etc/nixos || exit 1

check() {  # check <attr> -> 0 if it builds (passes), 1 if it fails
  nix build ".#checks.x86_64-linux.$1" --no-link >/dev/null 2>&1
}

echo "=== 1. baseline: all three checks pass on the current tree ==="
for c in format statix deadnix; do
  if check "$c"; then echo "  $c: PASS"; else echo "  $c: FAIL (unexpected!)"; fi
done

cp chill-stats.nix /tmp/orig.nix

echo
echo "=== 2. break FORMATTING deliberately ==="
printf '{\n  services.x=   {enable=true;};\n}\n' > chill-stats.nix
if check format; then
  echo "  format: ❌ accepted badly-formatted input - NOT A GATE"
else
  echo "  format: ✅ REJECTED"
fi
cp /tmp/orig.nix chill-stats.nix

echo
echo "=== 3. break DEADNIX deliberately (unused lambda args) ==="
printf '{\n  lib,\n  pkgs,\n  ...\n}:\n{\n  environment.systemPackages = [ ];\n}\n' > chill-stats.nix
nix run nixpkgs#nixfmt -- chill-stats.nix 2>/dev/null   # keep format check green
if check deadnix; then
  echo "  deadnix: ❌ accepted unused bindings - NOT A GATE"
else
  echo "  deadnix: ✅ REJECTED"
fi
cp /tmp/orig.nix chill-stats.nix

echo
echo "=== 4. break STATIX deliberately (empty let) ==="
printf '{\n  x =\n    let\n    in\n    1;\n}\n' > chill-stats.nix
nix run nixpkgs#nixfmt -- chill-stats.nix 2>/dev/null
if check statix; then
  echo "  statix: ❌ accepted an anti-pattern - NOT A GATE"
else
  echo "  statix: ✅ REJECTED"
fi
cp /tmp/orig.nix chill-stats.nix

echo
echo "=== 5. statix.toml is actually honoured (repeated_keys must stay OFF) ==="
if check statix; then
  echo "  ✅ repeated_keys still disabled - the config IS being read"
else
  echo "  ❌ statix now fails on the real tree - statix.toml is being ignored"
fi

echo
echo "=== 6. restored ==="
nix flake check 2>&1 | tail -1
echo "  chill-stats.nix modified: $(git diff --name-only chill-stats.nix | wc -l) files"
rm -f /tmp/orig.nix
