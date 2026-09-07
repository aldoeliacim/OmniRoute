#!/usr/bin/env python3
"""Read-only public-torrent GC planner. Destructive apply is unsupported.

Current arr identity and byte equality are candidate evidence, NOT a safe
transaction. See GC-TRANSACTION.md. Apply fails before storage/API access.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import math
import os
from pathlib import Path
import stat


def file_identity(path):
    s = os.stat(path, follow_symlinks=False)
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)


def same_bytes(source, destination, expected):
    """Compare regular files, detect concurrent writes, never accept symlinks."""
    def fingerprint(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(source, flags), 'rb') as a, \
            os.fdopen(os.open(destination, flags), 'rb') as b:
        sa, sb = os.fstat(a.fileno()), os.fstat(b.fileno())
        if not all(stat.S_ISREG(s.st_mode) and s.st_size == expected for s in (sa, sb)):
            return False
        def digest(f):
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
                h.update(chunk)
            return h.digest()
        equal = digest(a) == digest(b)
        return equal and all(fingerprint(before) == fingerprint(os.fstat(f.fileno()))
                             == fingerprint(os.stat(path, follow_symlinks=False))
                             for before, f, path in ((sa, a, source), (sb, b, destination)))


def obligations_met(t, prefs, policy):
    ratio, age = float(t['ratio']), float(t['seeding_time'])
    if not math.isfinite(ratio) or not math.isfinite(age):
        return False
    if ratio < policy['min_ratio'] or age < policy['min_seed_seconds']:
        return False
    for field, global_key, actual, multiplier in (
            ('ratio_limit', 'max_ratio', ratio, 1),
            ('seeding_time_limit', 'max_seeding_time', age, 60),
            ('inactive_seeding_time_limit', 'max_inactive_seeding_time', None, 60)):
        limit = float(t[field])
        if limit == -2:
            enabled = prefs[global_key + '_enabled']
            if not isinstance(enabled, bool):
                return False
            limit = float(prefs[global_key]) if enabled else -1
        if not math.isfinite(limit) or limit < -1:
            return False
        # Inactive time cannot be proven by wall-clock last_activity. Retain.
        if limit >= 0 and (actual is None or actual < limit * multiplier):
            return False
    return True


def eligible(t, files, props, prefs, proofs, guard, policy, snapshots=None):
    """Point-in-time candidate predicate, never destructive authorization."""
    snapshots = {} if snapshots is None else snapshots
    try:
        guard.check()
        if props['is_private'] is not False or t['private'] is not False:
            return False
        if t['progress'] != 1 or t['state'] not in ('stoppedUP', 'pausedUP'):
            return False
        if not obligations_met(t, prefs, policy) or not proofs or not files:
            return False
        save = Path(t['save_path'])
        if save.resolve(strict=True) != save or not (save == guard.root or guard.contains(save)):
            return False
        content = Path(t['content_path'])
        if not guard.contains(content) or content.resolve(strict=True) != content:
            return False
        seen = set()
        for f in files:
            name = Path(f['name'])
            if name.is_absolute() or '..' in name.parts or f['priority'] <= 0 or f['progress'] != 1:
                return False
            source = save / name
            if source != content and content not in source.parents:
                return False
            if source in seen or not guard.contains(source) or source.resolve(strict=True) != source:
                return False
            seen.add(source)
            proof = proofs[str(source)]
            destination = Path(proof['path'])
            size = f['size']
            if not proof['file_id'] or size <= 0 or proof['size'] != size:
                return False
            # A library copy in the deletion tree is not a surviving copy.
            dest = destination.resolve(strict=True)
            if dest != destination or dest == guard.root or guard.root in dest.parents:
                return False
            snapshots[str(source)] = file_identity(source)
            snapshots[str(destination)] = file_identity(destination)
            if dest == source or not same_bytes(source, destination, size):
                return False
        if content.is_dir():
            actual = set()
            for root, directories, names in os.walk(content, followlinks=False):
                snapshots[str(root)] = file_identity(root)
                if any((Path(root) / d).is_symlink() for d in directories):
                    return False
                actual.update(Path(root) / n for n in names)
            if actual != seen:
                return False
        guard.check()
        return all(file_identity(p) == before for p, before in snapshots.items())
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return False


class HTTP:
    def __init__(self, base, headers=None, timeout=10):
        self.base, self.headers, self.timeout = base.rstrip('/'), headers or {}, timeout
    def get(self, endpoint, **query):
        url = self.base + '/' + endpoint
        if query:
            url += '?' + urllib.parse.urlencode(query)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=self.headers),
                                        timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            code = exc.code; exc.close()
            raise RuntimeError('HTTP status ' + str(code)) from None


class MountGuard:
    def __init__(self, root, source, fstype='zfs'):
        self.root, self.source, self.fstype = Path(root), source, fstype
        self.identity = None
    def check(self):
        if self.root.resolve(strict=True) != self.root:
            raise RuntimeError('mount path must be canonical')
        def unescape(s):
            return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), s)
        matches = []
        self.nested_mounts = []
        nested_identity = []
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            a, b = line.split(' - ', 1)
            fields, fs = a.split(), b.split()
            mountpoint = Path(unescape(fields[4]))
            if self.root in mountpoint.parents:
                self.nested_mounts.append(mountpoint)
                nested_identity.append((fields[0], fields[2], fields[3], fields[4], fs[0], fs[1]))
            if unescape(fields[4]) == str(self.root):
                if unescape(fields[3]) != '/':
                    raise RuntimeError('subtree bind mount refused')
                matches.append((fields[0], fields[2], fs[0], unescape(fs[1])))
        if len(matches) != 1 or matches[0][2:] != (self.fstype, self.source):
            raise RuntimeError('expected mount absent or replaced')
        identity = matches[0] + (self.root.stat().st_dev, tuple(sorted(nested_identity)))
        if self.identity is not None and self.identity != identity:
            raise RuntimeError('mount identity changed')
        self.identity = identity
        return identity
    def contains(self, path):
        self.check()
        p = Path(path).resolve(strict=True)
        return (self.root in p.parents and p.stat().st_dev == self.root.stat().st_dev
                and not any(m == p or m in p.parents or p in m.parents
                            for m in self.nested_mounts))


class Arr:
    def __init__(self, client, kind):
        if kind not in ('sonarr', 'radarr'):
            raise ValueError('unknown arr')
        self.client, self.kind = client, kind
    def proofs(self, torrent_hash):
        records, page, total = [], 1, None
        while True:
            response = self.client.get('history', page=page, pageSize=500, eventType=3)
            count = response['totalRecords']
            if total is not None and total != count:
                raise RuntimeError('history changed during pagination; retry next run')
            total = count
            batch = response['records']
            records.extend(batch)
            if len(records) == total:
                break
            if not batch or len(records) > total or page >= 10000:
                raise RuntimeError('incomplete history')
            page += 1
        proofs = {}
        for r in records:
            if r.get('downloadId', '').lower() != torrent_hash.lower():
                continue
            if r['eventType'] not in (3, 'downloadFolderImported'):
                continue
            data = r['data']
            source = data['droppedPath']
            if not Path(source).is_absolute() or '..' in Path(source).parts:
                raise RuntimeError('noncanonical import source')
            if self.kind == 'sonarr':
                item = self.client.get('episode/' + str(r['episodeId']))
                file_id, endpoint = item['episodeFileId'], 'episodefile/'
            else:
                item = self.client.get('movie/' + str(r['movieId']))
                file_id, endpoint = item['movieFileId'], 'moviefile/'
            if not file_id:
                raise RuntimeError('current arr file absent')
            f = self.client.get(endpoint + str(file_id))
            if f['id'] != file_id:
                raise RuntimeError('arr identity mismatch')
            proof = dict(file_id=file_id, path=f['path'], size=f['size'])
            if source in proofs and proofs[source] != proof:
                raise RuntimeError('ambiguous per-file import')
            proofs[source] = proof
        return proofs


class Collector:
    def __init__(self, qbt, arrs, guard, manifest, policy, *, disk=shutil.disk_usage,
                 clock=time.monotonic, sleep=time.sleep, deadline=120, poll=2):
        self.qbt, self.arrs, self.guard = qbt, arrs, guard
        # Legacy manifest/timing arguments remain accepted but never drive I/O.
        self.manifest, self.policy = Path(manifest), policy
        self.disk, self.clock, self.sleep = disk, clock, sleep
        self.deadline, self.poll = deadline, poll
    def usage(self):
        self.guard.check()
        return self.disk(self.guard.root)
    def current_proofs(self, torrent_hash):
        proofs = {}
        # Both services must be available. Do not combine partial history on outage.
        for arr in self.arrs:
            for source, proof in arr.proofs(torrent_hash).items():
                if source in proofs and proofs[source] != proof:
                    return None
                proofs[source] = proof
        return proofs
    def assess(self, t):
        self.evidence = None
        self.guard.check()
        if (t.get('private') is not False or t.get('progress') != 1 or
                t.get('state') not in ('stoppedUP', 'pausedUP')):
            return None
        if (self.qbt.get('torrents/properties', hash=t['hash']).get('is_private') is not False or
                not obligations_met(t, self.qbt.get('app/preferences'), self.policy)):
            return None
        proofs = self.current_proofs(t['hash'])
        files = self.qbt.get('torrents/files', hash=t['hash'])
        snapshots = {}
        if not eligible(t, files, self.qbt.get('torrents/properties', hash=t['hash']),
                        self.qbt.get('app/preferences'), proofs, self.guard, self.policy, snapshots):
            return None
        # Hashing an entire season can take minutes. Re-resolve arr identities and
        # qBt deletion metadata after that work, without trusting a stale snapshot.
        live = self.qbt.get('torrents/info')
        fresh = next((x for x in live if x['hash'] == t['hash']), None)
        content = Path(t['content_path']).resolve()
        if any(content == (p := Path(other['content_path']).resolve()) or
               content in p.parents or p in content.parents
               for other in live if other['hash'] != t['hash']):
            return None
        fields = ('hash', 'save_path', 'content_path', 'progress', 'state', 'private',
                  'ratio_limit', 'seeding_time_limit', 'inactive_seeding_time_limit')
        if not fresh or any(fresh[k] != t[k] for k in fields):
            return None
        if (self.qbt.get('torrents/files', hash=t['hash']) != files or
                self.qbt.get('torrents/properties', hash=t['hash'])['is_private'] is not False or
                not obligations_met(fresh, self.qbt.get('app/preferences'), self.policy) or
                self.current_proofs(t['hash']) != proofs):
            return None
        if not all(file_identity(p) == before for p, before in snapshots.items()):
            return None
        self.evidence = dict(proofs=proofs, snapshots=snapshots)
        return [str(Path(t['save_path']) / f['name']) for f in files]
    def run(self, *, apply=False, high=85, target=75):
        # This guard is deliberately before usage/assessment/state access, including
        # low-pressure runs. Deployment's absent --apply is not a safety boundary.
        if apply:
            return refuse_apply()
        before = self.usage()
        if before.used / before.total * 100 < high:
            return 0
        candidates = self.qbt.get('torrents/info')
        candidates.sort(key=lambda t: -t.get('seeding_time', 0))
        candidate_count = 0
        for original in candidates:
            h = original['hash']
            if not re.fullmatch(r'[a-fA-F0-9]{40}|[a-fA-F0-9]{64}', h):
                continue
            # Fetch fresh identities and paths immediately before each assessment.
            live = self.qbt.get('torrents/info')
            t = next((t for t in live if t['hash'] == h), None)
            if not t:
                continue
            # Never delete a tree shared by another torrent (even if it is public).
            content = Path(t['content_path']).resolve()
            if any(content == (p := Path(other['content_path']).resolve()) or
                   content in p.parents or p in content.parents
                   for other in live if other['hash'] != h):
                continue
            try:
                paths = self.assess(t)
            except Exception as exc:
                # Fail the whole run on missing API evidence; no partial arr union.
                print(json.dumps(dict(status='evidence-error', hash=h,
                                      error=type(exc).__name__)), file=sys.stderr)
                return 2
            if not paths:
                continue
            candidate_count += 1
            print(json.dumps(dict(status='dry-run-candidate', hash=h, files=len(paths),
                                  apply_supported=False)))
        return 0 if candidate_count else 2


def refuse_apply():
    print(json.dumps(dict(status='apply-blocked', apply_supported=False,
                          reason='safe destructive transaction not implemented; '
                                 'see GC-TRANSACTION.md')), file=sys.stderr)
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true',
                        help='unsupported: fails closed without storage/API access')
    parser.add_argument('--mount', default='/downloads')
    parser.add_argument('--mount-source', default='scratch/downloads')
    parser.add_argument('--state-dir', default='/var/lib/chill-downloads-gc',
                        help='legacy compatibility only; state is never read or changed')
    parser.add_argument('--qbt-url', default='http://127.0.0.1:8080/api/v2')
    parser.add_argument('--high', type=float, default=85)
    parser.add_argument('--target', type=float, default=75)
    args = parser.parse_args()
    if not 0 < args.target < args.high < 100:
        parser.error('require 0 < target < high < 100')
    if args.apply:
        return refuse_apply()
    # Read-only planning needs no mutable state or process lock. Never inspect,
    # append to, or replay an old collector's possibly incomplete journal.
    arrs = []
    for kind, port in (('sonarr', 8989), ('radarr', 7878)):
        key = ET.parse('/var/lib/' + kind + '/config.xml').findtext('ApiKey')
        if not key:
            raise RuntimeError('missing arr credential')
        arrs.append(Arr(HTTP(f'http://127.0.0.1:{port}/api/v3', {'X-Api-Key': key}), kind))
    collector = Collector(HTTP(args.qbt_url), arrs, MountGuard(args.mount, args.mount_source),
        Path(args.state_dir) / 'manifest.jsonl', dict(min_seed_seconds=86400, min_ratio=1))
    return collector.run(high=args.high, target=args.target)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        # Do not log API URLs/headers/credentials in exceptions.
        print('GC aborted: ' + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
