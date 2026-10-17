#!/usr/bin/env bash
# Evaluate the real NixOS configuration: reject the known-unsafe hardware stack.
# No source mutations, builds, service changes, lock updates or reboots.
set -euo pipefail
if (( $# != 1 )); then
  printf 'Usage: %s /absolute/flake/path\n' "$0" >&2
  exit 2
fi
flake=$1
work=$(mktemp -d "${TMPDIR:-/tmp}/gpu-platform-test.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

has_rollback=$(nix eval --no-write-lock-file --json --apply 's: s ? hardware-trial-rollback' "$flake#nixosConfigurations.huitecoya.config.systemd.services")
if [[ "$has_rollback" != true ]]; then
  printf 'FAIL: unconfirmed trial has no automatic rollback\n' >&2
  exit 1
fi
condition=$(nix eval --no-write-lock-file --raw "$flake#nixosConfigurations.huitecoya.config.systemd.services.hardware-trial-rollback.unitConfig.ConditionPathExists")
[[ "$condition" == /var/lib/hardware-trial/armed ]]
printf 'PASS: rollback is guarded by an explicit trial marker\n'

version=$(nix eval --no-write-lock-file --raw "$flake#nixosConfigurations.huitecoya.config.boot.kernelPackages.kernel.version")
python3 - "$version" <<'PY'
import sys
version = tuple(map(int, sys.argv[1].split('.')[:2]))
assert version >= (7, 2), f'unsafe Battlemage/bnxt kernel: {sys.argv[1]} (requires tested 7.2+ stack)'
print('PASS: selected kernel meets the GPU/NIC platform floor')
PY

# A successful drvPath evaluation must traverse all NixOS assertions.
nix eval --no-write-lock-file --raw "$flake#nixosConfigurations.huitecoya.config.system.build.toplevel.drvPath" > "$work/valid"
printf 'PASS: complete production system evaluates\n'

reject() {
  local label=$1 override=$2 expected=$3
  local expr
  expr="let f = builtins.getFlake \"$flake\"; lib = f.inputs.nixpkgs.lib; p = f.inputs.nixpkgs.legacyPackages.x86_64-linux; in (f.nixosConfigurations.huitecoya.extendModules { modules = [ ({ ... }: { $override }) ]; }).config.system.build.toplevel.drvPath"
  if nix eval --impure --no-write-lock-file --raw --expr "$expr" > "$work/out" 2> "$work/err"; then
    printf 'FAIL: %s was accepted\n' "$label" >&2
    exit 1
  fi
  if ! grep -Fq "$expected" "$work/err"; then
    printf 'FAIL: %s failed for the wrong reason\n' "$label" >&2
    cat "$work/err" >&2
    exit 1
  fi
  printf 'PASS: rejected %s at the production assertion\n' "$label"
}

reject 'original 6.12 GPU reset-storm stack' \
  'boot.kernelPackages = lib.mkForce p.linuxPackages_6_12;' \
  'huitecoya requires the tested Linux 7.2+'
reject '6.18 BCM57416 regression window' \
  'boot.kernelPackages = lib.mkForce p.linuxPackages_6_18;' \
  'huitecoya requires the tested Linux 7.2+'
reject 'old ZFS userspace with the new kernel module' \
  'boot.zfs.package = lib.mkForce p.zfs_2_4;' \
  'huitecoya requires ZFS 2.4.4+'
printf 'PASS: GPU platform regression cases\n'
