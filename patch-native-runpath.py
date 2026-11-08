#!/usr/bin/env python3
"""Give natively compiled Node addons a RUNPATH into the flake-pinned libraries.

An addon dlopen()ed by the Nix node process resolves libc/libm/libstdc++/libgcc_s through
the process (node links them). Anything else it NEEDs (keytar: libsecret, glib) must be on
its own RUNPATH, or the addon fails to load where no FHS /usr/lib exists (Nix sandbox,
systemd unit). This sets RUNPATH only on addons that have none and need more than the
process provides, then proves each patched addon's NEEDED entries all resolve.

Usage: patch-native-runpath.py <node_modules> <patchelf> <libdir>...
"""
import os
import subprocess
import sys
from pathlib import Path

PROCESS_PROVIDED = ('libc.so', 'libm.so', 'libpthread.so', 'libdl.so', 'librt.so', 'ld-linux',
                    'libstdc++.so', 'libgcc_s.so')

root, patchelf, libdirs = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
for d in libdirs:
    if not Path(d).is_dir():
        raise SystemExit(f'libdir missing: {d}')


def pe(*args):
    return subprocess.run([patchelf, *args], capture_output=True, text=True, check=True).stdout.split()


patched = 0
for dirpath, _, files in os.walk(root):
    for name in files:
        if not name.endswith('.node'):
            continue
        path = Path(dirpath) / name
        if path.is_symlink() or path.read_bytes()[:4] != b'\x7fELF':
            continue
        try:
            needed = pe('--print-needed', str(path))
            rpath = ''.join(pe('--print-rpath', str(path)))
        except subprocess.CalledProcessError:
            continue  # foreign-architecture prebuild patchelf cannot parse
        if any(n.startswith('libc.musl') for n in needed):
            continue  # musl prebuild: never loaded by a glibc node; leave untouched
        extra = [n for n in needed if not n.startswith(PROCESS_PROVIDED)]
        if not extra or rpath:
            continue
        missing = [n for n in extra if not any((Path(d) / n).exists() for d in libdirs)]
        if missing:
            raise SystemExit(f'{path.relative_to(root)}: would stay unresolved: {missing}')
        subprocess.run([patchelf, '--set-rpath', ':'.join(libdirs), str(path)], check=True)
        patched += 1
        print(f'runpath_set {path.relative_to(root)} needs={",".join(extra)}')
print(f'native_runpath_patched={patched}')
