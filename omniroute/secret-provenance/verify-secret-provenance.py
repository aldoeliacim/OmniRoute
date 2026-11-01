#!/usr/bin/env python3
"""Fail-closed exact public archive provenance plus syntactic non-secret proof.

No detector values are printed. A public archive match does not prove that a
credential is inactive. This checker deliberately does not read upstream's
project-wide gitleaks allowlist, which excludes release and dependency trees.
"""
from dataclasses import dataclass
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tarfile

ARCHIVE_SHA256 = '4fb570f7db3099fc1cc01d16f4e37c0c1a1cb43049ff3e85fbfbfa86c66b86a7'
PARSER_SHA256 = '201724d1415df7749087d9d6e88af50f2bcafe2eb68dfbe9347f49d3361ff426'
CLASSIFIER_SHA256 = 'ff79bbfeeab285d676880977c2d95202d749a2a693404a8080d53bd962f76eeb'
SOURCE_REVIEW = {
    'src/app/(dashboard)/dashboard/KimiSponsorBanner.tsx': ('banner-one.tsx', 'ba7b5270b8e1868c5c131a47429eb6d3cbb4f83f', 25),
    'src/app/(dashboard)/dashboard/CheaperInferenceSponsorBanner.tsx': ('banner-two.tsx', '7c2c58d5d7193d135514f0688e743ad3299c064e', 17),
    'src/i18n/messages/uz.json': ('translation.json', '4ca4677d9b5bbbb9bd870792fba1d4e6537402d1', 7750),
}
REBUILT_PATHS = {
    'dist/src/mitm/cliproxyAccountHealth-Y46VUHP3.js': 'dist/src/mitm/cliproxyAccountHealth-CRCGUTIL.js',
    'dist/src/mitm/chunk-23T4IQ2O.js': 'dist/src/mitm/chunk-4OXJDLPV.js',
}
# Three complete-file pins were reproduced byte-identically by both builds;
# two additional release-specific pins have an independently verified unique
# matching public occurrence in each build and the upstream archive. Every
# pinned finding must still occur in the corresponding public archive member.
REPRODUCED_FILES = {
    'dist/.build/next/server/chunks/_0uek6yz._.js': '33b6452d737a04608de7d5fc84f9903a2b60691b4ff31c8f06a45f8765ff51c2',
    'dist/.build/next/server/chunks/ssr/_1sz7f5e._.js': '21cf119bf9adae22d8da0d893c913324c5d1d126baa6a9ad951264f32b415959',
    'dist/.build/next/server/chunks/_1s0_6b1._.js': '10eb1415765ed73b04d9f5fb9fae5cd41a1b290c025b26302ff13626e53050be',
    'dist/open-sse/services/compression/compressionWorker.js': '4bf61235f2bcb8ccb56a5e61aacc11b876fd0bac2506fe436ca5df675e12e87d',
    'dist/open-sse/mcp-server/server.js': '718bb8764d3ded57b6bce955a9da8469ffa546b520f5264c06643495d231a1b1',
}


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def approved_config(path):
    return path.read_bytes() == b'[extend]\nuseDefault = true\n'


def approved_classifier(path):
    return sha256(path) == CLASSIFIER_SHA256


def git_blob_sha1(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


@dataclass(frozen=True)
class CandidateInventory:
    files: dict
    links: dict
    metadata: dict


def entry_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def reject_directory_cycles(edges):
    # Physical child directories and admitted directory links form one runtime
    # traversal graph. Path.resolve alone misses a/link -> b, b/link -> a.
    visiting, complete = set(), set()
    stack = [(node, False) for node in edges]
    while stack:
        node, leaving = stack.pop()
        if leaving:
            visiting.remove(node); complete.add(node)
            continue
        if node in complete:
            continue
        if node in visiting:
            raise ValueError('cyclic candidate directories')
        visiting.add(node); stack.append((node, True))
        stack.extend((target, False) for target in edges.get(node, ()))


def inventory_candidate(release):
    """Enumerate every candidate entry without following directory symlinks."""
    release = release.resolve(strict=True)
    files, links, metadata, edges, targets = {}, {}, {}, {}, {}
    metadata[''] = entry_identity(release.stat())
    stack = [release]
    while stack:
        directory = stack.pop()
        edges.setdefault(directory, set())
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            raise ValueError('candidate enumeration failed') from exc
        for entry in entries:
            path = Path(entry.path)
            relative = path.relative_to(release).as_posix()
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ValueError('candidate stat failed') from exc
            metadata[relative] = entry_identity(info)
            edges.setdefault(path.parent, set())
            mode = info.st_mode
            if stat.S_ISLNK(mode):
                try:
                    link_text = os.readlink(path)
                except OSError as exc:
                    raise ValueError('candidate link read failed') from exc
                if Path(link_text).is_absolute():
                    raise ValueError('absolute candidate link')
                try:
                    resolved = path.resolve(strict=True)
                    resolved.relative_to(release)
                except (OSError, RuntimeError, ValueError) as exc:
                    raise ValueError('unsafe candidate link') from exc
                links[relative] = link_text
                targets[relative] = resolved.relative_to(release).as_posix()
                if resolved.is_dir():
                    edges[path.parent].add(resolved)
            elif stat.S_ISDIR(mode):
                edges[path.parent].add(path)
                stack.append(path)
            elif stat.S_ISREG(mode):
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(fd, 'rb') as stream:
                        opened = os.fstat(stream.fileno())
                        if entry_identity(opened) != entry_identity(info):
                            raise ValueError('candidate changed before file read')
                        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                        if entry_identity(os.fstat(stream.fileno())) != entry_identity(opened):
                            raise ValueError('candidate changed during file read')
                    after = path.stat(follow_symlinks=False)
                except OSError as exc:
                    raise ValueError('candidate file read failed') from exc
                if entry_identity(after) != entry_identity(info):
                    raise ValueError('candidate changed during enumeration')
                files[relative] = entry_identity(after) + (digest,)
            else:
                raise ValueError('special candidate file')
    for target in targets.values():
        if target not in files and (release / target) not in edges:
            raise ValueError('candidate link target not covered')
    reject_directory_cycles(edges)
    return CandidateInventory(files, links, metadata)


def relocated_exact(candidate, original, old_reference, new_reference, secret):
    """Accept one reviewed chunk rename only when every other byte is identical."""
    return bool(secret and old_reference != new_reference and
                original.count(old_reference) == 1 and candidate.count(new_reference) == 1 and
                original.count(secret) == 1 and candidate.count(secret) == 1 and
                original.replace(old_reference, new_reference, 1) == candidate)


def public_context_exact(candidate, original, row):
    """Bind one scanner occurrence to a unique identical public context."""
    value = row['Secret'].encode()
    match = row['Match'].encode()
    if not value or not match or match.count(value) != 1 or candidate.count(value) != original.count(value):
        return False
    lines = candidate.split(b'\n')
    line_no = row['StartLine']
    if type(line_no) is not int or not 1 <= line_no <= len(lines):
        return False
    line = lines[line_no - 1]
    if line.count(match) != 1:
        return False
    at = sum(len(part) + 1 for part in lines[:line_no - 1]) + line.index(match) + match.index(value)
    if at < 64 or at + len(value) + 64 > len(candidate):
        return False
    context = candidate[at - 64:at + len(value) + 64]
    return (candidate.count(context) == 1 and original.count(context) == 1 and
            original.find(context) == at - 64)


def scanner_command(scanner, target, config):
    # The artifact must not authorize its own findings with inline allow comments
    # or a caller-working-directory .gitleaksignore. Nix pins this empty policy.
    ignore = config.with_name('gitleaks-empty.ignore')
    if not stat.S_ISREG(ignore.lstat().st_mode) or ignore.read_bytes() != b'':
        raise ValueError('untrusted ignore policy')
    return [str(scanner), 'dir', str(target), '--config', str(config),
            '--gitleaks-ignore-path', str(ignore), '--ignore-gitleaks-allow',
            '--max-target-megabytes=0', '--no-banner', '--redact=0',
            '--report-format=json', '--report-path=-']


def scan_inventory(scanner, release, config, inventory):
    """One authenticated native detector process, one whole fragment per file.

    The manifest is committed verbatim; the adapter opens every ancestor and
    leaf without following links, verifies size/hash before detection, and only
    issues its completion receipt after ALL entries (including empty files).
    No fallback to directory scanning is safe here.
    """
    scanner_command(scanner, release, config)  # Authenticate the empty-ignore policy.
    version = subprocess.run([str(scanner), 'version'], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=30, check=False)
    if version.returncode != 0 or version.stdout.strip() != b'8.30.1':
        raise ValueError('scanner failed or incompatible')
    adapter = os.environ.get('GITLEAKS_INVENTORY')
    if not adapter or not Path(adapter).is_absolute():
        raise ValueError('missing pinned inventory scanner')
    manifest = json.dumps({
        'schema': 'gitleaks-inventory-v1', 'root': str(release),
        'files': [{'path': relative, 'size': item[5], 'sha256': item[-1]}
                  for relative, item in sorted(inventory.files.items())],
    }, ensure_ascii=True, separators=(',', ':')).encode()
    p = subprocess.run([adapter], input=manifest, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=1750, check=False)
    if p.returncode not in (0, 1):
        raise ValueError('inventory scanner failed')
    result = json.loads(p.stdout)
    fields = {'schema', 'config_sha256', 'manifest_sha256', 'scanned_files', 'scanned_bytes', 'findings'}
    if not isinstance(result, dict) or set(result) != fields:
        raise ValueError('invalid coverage receipt')
    if (result['schema'] != 'gitleaks-inventory-v1' or
        result['config_sha256'] != 'e163e53b9e7e8a8511e77271e2b323ed057759542a6d988258afe3a1fa329caf' or
        result['manifest_sha256'] != hashlib.sha256(manifest).hexdigest() or
        type(result['scanned_files']) is not int or result['scanned_files'] != len(inventory.files) or
        type(result['scanned_bytes']) is not int or
        result['scanned_bytes'] != sum(item[5] for item in inventory.files.values())):
        raise ValueError('incomplete inventory coverage')
    rows = result['findings']
    if not isinstance(rows, list) or (p.returncode == 0) != (len(rows) == 0):
        raise ValueError('inconsistent scanner result')
    for row in rows:
        if not isinstance(row, dict) or row.get('File') not in inventory.files:
            raise ValueError('finding outside scanned inventory')
    return rows


def source_exception(relative, row, data, reviewdir, scanner, config):
    entry = SOURCE_REVIEW.get(relative)
    if not entry or row.get('RuleID') != 'generic-api-key' or row.get('StartLine') != entry[2]:
        return False
    reference = reviewdir / entry[0]
    original = reference.read_bytes()
    if git_blob_sha1(original) != entry[1] or data != original:
        return False
    # Compare the whole occurrence against a fresh, default-rules scanner run
    # over the independently Git-blob-pinned file, not caller-provided columns.
    p = subprocess.run(scanner_command(scanner, reference, config),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, check=False)
    if p.returncode != 1:
        raise ValueError('reference scanner failed')
    reference_rows = json.loads(p.stdout or b'[]')
    fields = ('RuleID', 'Secret', 'Match', 'StartLine', 'EndLine', 'StartColumn', 'EndColumn')
    if not isinstance(reference_rows, list) or len(reference_rows) != 1:
        raise ValueError('invalid reviewed reference scan')
    return all(row.get(k) == reference_rows[0].get(k) for k in fields)


def validate_row(row, release):
    if not isinstance(row, dict):
        raise ValueError('malformed finding')
    for key in ('Secret', 'Match', 'RuleID', 'File'):
        if not isinstance(row.get(key), str) or not row[key] or row[key] == 'REDACTED':
            raise ValueError('missing finding field')
    for key in ('StartLine', 'EndLine', 'StartColumn', 'EndColumn'):
        if type(row.get(key)) is not int or row[key] < 1:
            raise ValueError('invalid location')
    path = Path(row['File'])
    if not path.is_absolute(): path = release / path
    rel = path.relative_to(release)
    if not rel.parts or '..' in rel.parts or path.resolve(strict=True) != path:
        raise ValueError('unsafe finding path')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 128 * 1024 * 1024:
        raise ValueError('unsafe finding file')
    return rel.as_posix(), path


def looks_like_code(value):
    # Fail-fast hint only; acceptance still requires exact AST-node proof.
    return bool(re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]*(?:=[A-Za-z_$][A-Za-z0-9_$]*)?\.[A-Za-z_$][A-Za-z0-9_$]*', value))


def is_nonliteral(row, path, node, parser, classifier):
    if path.suffix not in ('.js', '.mjs', '.cjs') or row['RuleID'] != 'generic-api-key':
        return False
    payload = {'source': path.read_text(encoding='utf8', errors='strict'), 'match': row['Match'],
               'secret': row['Secret'], 'line': row['StartLine'], 'rule': row['RuleID']}
    p = subprocess.run([str(node), str(classifier), str(parser)], input=json.dumps(payload).encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False)
    if p.returncode != 0:
        raise ValueError('parser failed')
    output = json.loads(p.stdout)
    if set(output) != {'nonliteral'} or type(output['nonliteral']) is not bool:
        raise ValueError('invalid parser verdict')
    return output['nonliteral']


def check(scanner, release, archive, config, reviewdir, node, parser, classifier):
    release = release.resolve(strict=True)
    if not release.is_dir() or release == Path('/'):
        raise ValueError('invalid release')
    if (sha256(archive) != ARCHIVE_SHA256 or sha256(parser) != PARSER_SHA256 or
        not approved_config(config) or not approved_classifier(classifier)):
        raise ValueError('untrusted input')
    before = inventory_candidate(release)
    rows = scan_inventory(scanner, release, config, before)
    pending, seen = [], set()
    for row in rows:
        relative, path = validate_row(row, release)
        identity = (relative, row['RuleID'], row['StartLine'], row['StartColumn'],
                    row['EndLine'], row['EndColumn'], row['Secret'])
        if identity in seen: raise ValueError('duplicate finding')
        seen.add(identity)
        pending.append((relative, path, row))
    public = set()
    with tarfile.open(archive, 'r:gz') as t:
        for m in t:
            if not m.isfile(): continue
            if not m.name.startswith('package/') or m.size > 128 * 1024 * 1024:
                raise ValueError('invalid archive')
            f = t.extractfile(m)
            if f is None: raise ValueError('archive read failure')
            member, data = m.name.removeprefix('package/'), f.read()
            for i, (relative, path, row) in enumerate(pending):
                if i in public:
                    continue
                secret = row['Secret'].encode()
                if member == REBUILT_PATHS.get(relative, relative) and secret in data:
                    candidate = path.read_bytes()
                    pinned = REPRODUCED_FILES.get(relative)
                    if (candidate == data or (pinned and sha256(path) == pinned) or
                        public_context_exact(candidate, data, row)):
                        public.add(i)
                elif (relative == 'dist/src/mitm/chunk-SX5JI4E5.js' and
                      member == 'dist/src/mitm/chunk-4OXJDLPV.js' and
                      relocated_exact(path.read_bytes(), data, b'chunk-ZBBL3RVK.js',
                                      b'chunk-NE2COX3A.js', secret)):
                    public.add(i)
    stats = {'total':len(rows), 'public_archive':len(public), 'nonliteral':0, 'reviewed_source':0, 'unknown':0}
    for i, (relative, path, row) in enumerate(pending):
        if i in public:
            continue
        if source_exception(relative, row, path.read_bytes(), reviewdir, scanner, config):
            stats['reviewed_source'] += 1
        elif not looks_like_code(row['Secret']):
            raise ValueError('unmatched findings')
    for i, (relative, path, row) in enumerate(pending):
        if i in public or source_exception(relative, row, path.read_bytes(), reviewdir, scanner, config):
            continue
        if is_nonliteral(row, path, node, parser, classifier):
            stats['nonliteral'] += 1
        else:
            stats['unknown'] += 1
    if stats['unknown']:
        raise ValueError('unmatched findings')
    if inventory_candidate(release) != before:
        raise ValueError('candidate changed during scan')
    return stats


def main():
    if len(sys.argv) != 9:
        raise ValueError('expected scanner release archive config reviewed-source node parser classifier')
    result = check(*(Path(x) for x in sys.argv[1:]))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError, json.JSONDecodeError, tarfile.TarError):
        print('secret_provenance=fail', file=sys.stderr)
        sys.exit(1)
