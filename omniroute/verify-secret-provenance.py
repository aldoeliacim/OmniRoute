#!/usr/bin/env python3
"""Gate a release against genuinely public upstream detector values.

Gitleaks raw JSON and detector values are held in memory only and never emitted.
A public match establishes provenance, not that a credential is inactive.
"""
import collections

import json
from pathlib import Path
import subprocess
import sys
import tarfile

REBUILT_PATHS = {
    'dist/src/mitm/cliproxyAccountHealth-Y46VUHP3.js': 'dist/src/mitm/cliproxyAccountHealth-CRCGUTIL.js',
    'dist/src/mitm/chunk-23T4IQ2O.js': 'dist/src/mitm/chunk-4OXJDLPV.js',
}


def classify(findings, members, release=None):
    groups = collections.Counter()
    for row in findings:
        value = row.get('Secret')
        if not isinstance(value, str) or not value or value == 'REDACTED':
            raise ValueError('scanner returned an unusable detector value')
        path = Path(row['File'])
        if release is not None:
            path = path.relative_to(release)
        relative = path.as_posix()
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('scanner reported a path outside the release')
        groups[(relative, value.encode('utf-8'))] += 1
    found = set()
    for upstream_path, data in members:
        for relative, value in groups:
            group = (relative, value)
            expected = REBUILT_PATHS.get(relative, relative)
            if group not in found and expected == upstream_path and value in data:
                found.add(group)
    return sum(groups.values()), sum(groups[x] for x in found), len(groups) - len(found)


def archive_members(archive_path):
    with tarfile.open(archive_path, 'r:gz') as archive:
        for member in archive:
            if member.isfile():
                if member.size > 128 * 1024 * 1024:
                    raise ValueError('upstream archive member exceeds verifier limit')
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError('upstream archive member unreadable')
                if not member.name.startswith('package/'):
                    raise ValueError('upstream archive member has an unexpected prefix')
                yield member.name.removeprefix('package/'), stream.read()


def check(scanner, release, archive):
    result = subprocess.run([scanner, 'dir', str(release), '--no-banner', '--redact=0',
        '--report-format=json', '--report-path=-', '--timeout=1700'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1750, check=False)
    if result.returncode not in (0, 1):
        raise ValueError('secret scanner failed to execute')
    findings = json.loads(result.stdout or b'[]')
    if not isinstance(findings, list) or (result.returncode == 0) != (not findings):
        raise ValueError('secret scanner result is inconsistent')
    total, public, unknown = classify(findings, archive_members(archive), Path(release).resolve())
    if unknown:
        raise ValueError(f'secret provenance check failed: {unknown} distinct unmatched finding groups')
    return total, public


def main():
    if len(sys.argv) != 4:
        raise ValueError('expected scanner, release and pinned upstream archive')
    total, public = check(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
    print(f'secret_provenance=pass public_findings={public} total_findings={total}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired, json.JSONDecodeError, tarfile.TarError):
        # Some parser errors may include raw values; never print exception text.
        print('secret_provenance=fail', file=sys.stderr)
        sys.exit(1)
