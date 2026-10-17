"""Evaluate real production assertions, including deliberately weakened sandboxes.

No source mutations, service changes or reboots. Run with the absolute flake path.
"""
import json
from pathlib import Path
import subprocess
import sys

flake = str(Path(sys.argv[1]).resolve())
base = f'builtins.getFlake {json.dumps(flake)}'
prefix = f'let f = {base}; lib = f.inputs.nixpkgs.lib; in '
changes = {
    'host reboot capability': 'CapabilityBoundingSet = [ "CAP_SYSLOG" "CAP_SYS_BOOT" ];',
    'ambient privilege broadening': 'AmbientCapabilities = [ "CAP_SYSLOG" "CAP_SYS_BOOT" ];',
    'system-manager socket access': 'RestrictAddressFamilies = [ "AF_INET" "AF_UNIX" ];',
    'missing reboot syscall filter': 'SystemCallFilter = [ ];',
    'writable sysrq control': 'ProtectKernelTunables = false;',
    'exposed GPU devices': 'PrivateDevices = false;',
    'root identity': 'User = "root";',
    'disabled no-new-privileges': 'NoNewPrivileges = false;',
    'writable host filesystem': 'ProtectSystem = "no";',
}
for label, override in [('production baseline', None), *changes.items()]:
    target = 'f.nixosConfigurations.huitecoya'
    if override:
        field, value = override.split('=', 1)
        override = field + '= lib.mkForce (' + value.rstrip(';').strip() + ');'
        target = f'({target}.extendModules {{ modules = [ ({{...}}: {{ systemd.services.xe-gpu-watchdog.serviceConfig = {{ {override} }}; }}) ]; }})'
    expression = prefix + target + '.config.system.build.toplevel.drvPath'
    result = subprocess.run(['nix', 'eval', '--impure', '--no-write-lock-file', '--raw',
                             '--expr', expression], capture_output=True, text=True, timeout=90)
    if override:
        assert result.returncode != 0, f'unsafe {label} was ACCEPTED'
        assert 'GPU failover must be unable to reboot' in result.stderr, result.stderr
        print(f'PASS: production assertion rejects {label}', flush=True)
    else:
        assert result.returncode == 0, result.stderr
        print('PASS: safe production baseline evaluates', flush=True)
