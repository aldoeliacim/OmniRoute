#!/nix/store/1wbgna3xlprfllr1ysgpy9xiz0rxzglz-python3-3.12.15/bin/python3.12 -I
"""Fixed root authority for the disabled OmniRoute promotion path.

Install only by a trusted root administrator from independently reviewed bytes.
The historical privileged operations are intentionally NOT implemented here.
"""
import os
import stat
import sys

PYTHON = '/nix/store/1wbgna3xlprfllr1ysgpy9xiz0rxzglz-python3-3.12.15/bin/python3.12'
GATE = '/var/lib/omniroute-promotion/root-promotion-gate.py'


def refuse(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)


def root_owned(path, directory):
    info = os.lstat(path)
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not kind or info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o022:
        refuse('ROOT_AUTHORITY_INVALID: ownership, mode or type')
    if not directory and (info.st_nlink != 1 or not info.st_mode & 0o111):
        refuse('ROOT_AUTHORITY_INVALID: gate link count or executable mode')


def main():
    if os.getuid() != 0 or os.geteuid() != 0:
        refuse('ROOT_AUTHORITY_INVALID: requires real root')
    # The entrypoint must be invoked by the exact pinned store interpreter, in
    # isolated mode, with the fixed script path (not -c, stdin, or an alias).
    argv = open('/proc/self/cmdline', 'rb').read().split(b'\0')[:-1]
    if (len(argv) < 3 or os.fsdecode(argv[0]) != PYTHON or argv[1] != b'-I'
            or os.fsdecode(argv[2]) != GATE or not sys.flags.isolated
            or os.readlink('/proc/self/exe') != PYTHON
            or sys.argv[0] != GATE):
        refuse('ROOT_AUTHORITY_INVALID: command identity')
    for path in ('/', '/var', '/var/lib', '/var/lib/omniroute-promotion'):
        root_owned(path, True)
    root_owned(GATE, False)
    if sys.argv[1:] == ['status']:
        print('PROMOTION_DISABLED: immutable authority installed; no operation authorized')
        return
    if sys.argv[1:] and sys.argv[1] in ('preswitch', 'switch'):
        refuse('UNQUALIFIED_PROMOTION_DRIVER: root promotion disabled')
    refuse('ROOT_AUTHORITY_INVALID: unsupported operation')


if __name__ == '__main__':
    try:
        main()
    except OSError:
        refuse('ROOT_AUTHORITY_INVALID: inaccessible authority')
