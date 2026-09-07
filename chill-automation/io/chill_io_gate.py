#!/usr/bin/env python3
"""Playback-first IO gate, explicit batch cgroups, durable owned changes.

Default CLI is read-only --once. --apply enables caps and owned batch signals;
--pause-rechecks additionally enables tagged qBt recheck stops. SIGTERM/INT
release only owned identities; failures remain durable for the next run.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CAP = 5 * 1024 * 1024
PERIOD = 5.0
DUTY = 0.25
TAG = 'chill-io-gate-owned'
STOPPED = {'stoppedDL', 'stoppedUP', 'pausedDL', 'pausedUP'}
CHECKING = {'checkingDL', 'checkingUP'}


def active_sessions(sessions):
    # Match the health probe's schema: unknown is never evidence of idle.
    if not isinstance(sessions, list):
        raise ValueError('invalid Sessions response')
    busy = False
    for row in sessions:
        if not isinstance(row, dict) or not ('Id' in row or 'NowPlayingItem' in row):
            raise ValueError('invalid session row')
        item, play = row.get('NowPlayingItem'), row.get('PlayState', {})
        if ((item is not None and not isinstance(item, dict)) or not isinstance(play, dict)
                or ('IsPaused' in play and type(play['IsPaused']) is not bool)):
            raise ValueError('invalid playback state')
        # Validate every row, even after one has already established playback.
        busy = busy or bool(item) and play.get('IsPaused') is not True
    return busy


def safe_prefix(prefix):
    p = Path(prefix)
    return (p.is_absolute() and str(p) == prefix and '..' not in p.parts
            and p.name != 'init.scope'
            and (p.suffix in ('.service', '.scope') or p.name == 'chill-batch.slice'))


def is_batch(p, prefixes):
    exe, cgroup, cmd = p['exe'], p['cgroup'], p['cmd']
    if 'jellyfin' in (exe + cgroup).lower():
        return False
    # Defense in depth for Jellyfin using generic Nix ffmpeg via a wrapper.
    if any('/transcodes/' in arg or '/jellyfin/' in arg for arg in cmd):
        return False
    if Path(exe).name not in ('ffmpeg', '.ffmpeg-wrapped'):
        return False
    return any(cgroup == prefix or cgroup.startswith(prefix.rstrip('/') + '/')
               for prefix in prefixes if safe_prefix(prefix))


def identity(p):
    return {k: p[k] for k in ('pid', 'start', 'boot', 'digest')}


class Processes:
    def __init__(self, prefixes, proc='/proc'):
        if not callable(getattr(os, 'pidfd_open', None)) or not callable(getattr(signal, 'pidfd_send_signal', None)):
            raise RuntimeError('Python pidfd support required; no numeric PID fallback')
        if not all(safe_prefix(prefix) for prefix in prefixes):
            raise ValueError('batch cgroups must be canonical service/scope units or chill-batch.slice')
        self.prefixes, self.proc = prefixes, Path(proc)
        self.boot = (self.proc / 'sys/kernel/random/boot_id').read_text().strip()
    def inspect(self, pid):
        try:
            base = self.proc / str(pid)
            fields = (base / 'stat').read_text().rsplit(')', 1)[1].split()
            exe = os.readlink(base / 'exe')
            cmd_bytes = (base / 'cmdline').read_bytes()
            cgroups = (base / 'cgroup').read_text().splitlines()
            cgroup = next(row.split(':', 2)[2] for row in cgroups if row.startswith('0::'))
            st = (base / 'exe').stat()
            digest = hashlib.sha256(cmd_bytes + repr((exe, st.st_dev, st.st_ino,
                                                      st.st_ctime_ns, cgroup)).encode()).hexdigest()
            return dict(pid=int(pid), start=int(fields[19]), boot=self.boot, digest=digest,
                        state=fields[0], exe=exe, cgroup=cgroup,
                        cmd=cmd_bytes.decode(errors='replace').strip('\0').split('\0'))
        except (FileNotFoundError, ProcessLookupError):
            return None
    def scan(self):
        found = []
        for child in self.proc.iterdir():
            if not child.name.isdigit(): continue
            try:
                p = self.inspect(int(child.name))
                if p and is_batch(p, self.prefixes): found.append(p)
            except (OSError, ValueError, IndexError, StopIteration):
                continue  # unknown new processes are excluded, not signaled
        return found
    def send(self, expected, sig):
        # pidfd binds the kernel process, not a reusable numeric PID. Re-read the
        # full identity AFTER opening it and never fall back to os.kill.
        try:
            fd = os.pidfd_open(expected['pid'])
        except ProcessLookupError:
            return False
        try:
            live = self.inspect(expected['pid'])
            if not live or identity(live) != expected:
                return False
            signal.pidfd_send_signal(fd, sig)
            return True
        except ProcessLookupError:
            return False
        finally:
            os.close(fd)


class HTTP:
    def __init__(self, base, headers=None, timeout=3):
        self.base, self.headers, self.timeout = base.rstrip('/'), headers or {}, timeout
    def request(self, endpoint, fields=None, query=None):
        url = self.base + '/' + endpoint
        if query: url += '?' + urllib.parse.urlencode(query)
        data = None if fields is None else urllib.parse.urlencode(fields).encode()
        req = urllib.request.Request(url, data=data, headers=self.headers,
                                     method='GET' if fields is None else 'POST')
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            code = exc.code; exc.close()
            raise RuntimeError('HTTP status ' + str(code)) from None
        return json.loads(body) if fields is None else None
    def get(self, endpoint, **query): return self.request(endpoint, query=query)
    def post(self, endpoint, **fields): return self.request(endpoint, fields=fields)


class Controller:
    def __init__(self, path, processes, qbt, *, pause_rechecks=False):
        self.path, self.processes, self.qbt = Path(path), processes, qbt
        self.pause_rechecks, self.last_pid = pause_rechecks, -1
        if self.path.is_symlink(): raise RuntimeError('symlink state refused')
        if self.path.exists():
            self.state = json.loads(self.path.read_text())
            if self.state.get('version') != 1 or any(not isinstance(self.state[k], dict)
                    for k in ('processes', 'limits', 'torrents')):
                raise RuntimeError('invalid ownership state; manual recovery required')
        else:
            self.state = dict(version=1, processes={}, limits={}, torrents={})
    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.state-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(self.state, f, sort_keys=True); f.write('\n')
                f.flush(); os.fsync(f.fileno())
            os.replace(name, self.path)
            fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try: os.fsync(fd)
            finally: os.close(fd)
        finally:
            if os.path.exists(name): os.unlink(name)
    def error(self, operation, exc):
        print(json.dumps(dict(event='retry-pending', operation=operation,
                              error=type(exc).__name__)), file=sys.stderr, flush=True)
    def pause_all(self):
        for p in self.processes.scan():
            key = str(p['pid'])
            existing = self.state['processes'].get(key)
            if existing and existing != identity(p):
                del self.state['processes'][key]; self.save(); existing = None
            if p['state'] in ('T', 't'):
                continue  # pre-existing manual stops are NEVER acquired
            if p['state'] not in ('S', 'R', 'D', 'I'):
                continue
            self.state['processes'][key] = identity(p)
            self.save()  # durable write-ahead ownership, before external mutation
            if not self.processes.send(identity(p), signal.SIGSTOP):
                del self.state['processes'][key]; self.save()
    def resume(self, key):
        owned = self.state['processes'][key]
        p = self.processes.inspect(owned['pid'])
        if p and identity(p) == owned:
            # SIGCONT also cancels a pending SIGSTOP on an uninterruptible task.
            # State != T is not proof that our STOP was never queued.
            if not self.processes.send(owned, signal.SIGCONT):
                return
        self.state['processes'].pop(key, None); self.save()
    def limit(self, direction, busy):
        endpoint = direction + 'Limit'
        current = self.qbt.get('transfer/' + endpoint)
        if not isinstance(current, int) or current < 0:
            raise RuntimeError('invalid transfer limit')
        entry = self.state['limits'].get(direction)
        if busy:
            if entry is None:
                entry = dict(prior=current, applied=min(current or CAP, CAP), confirmed=False)
                self.state['limits'][direction] = entry; self.save()
            elif entry['confirmed'] and current != entry['applied']:
                # An external editor changed a capped limit: preserve its new value.
                entry.update(prior=current, applied=min(current or CAP, CAP), confirmed=False)
                self.save()
            wanted = entry['applied']
        else:
            if entry is None: return
            if current != entry['applied']:
                del self.state['limits'][direction]; self.save(); return
            wanted = entry['prior']
        if current != wanted:
            self.qbt.post('transfer/set' + direction.title() + 'Limit', limit=wanted)
        if self.qbt.get('transfer/' + endpoint) != wanted:
            raise RuntimeError('limit readback mismatch')
        if busy:
            entry['confirmed'] = True
        else:
            del self.state['limits'][direction]
        self.save()
    def torrent_tick(self, busy):
        torrents = {t['hash']: t for t in self.qbt.get('torrents/info')}
        for h, owned in list(self.state['torrents'].items()):
            t = torrents.get(h)
            tags = {x.strip() for x in t.get('tags', '').split(',')} if t else set()
            if not t or t['added_on'] != owned['added_on'] or TAG not in tags:
                del self.state['torrents'][h]; self.save(); continue
            if not busy:
                if t['state'] in STOPPED:
                    self.qbt.post('torrents/start', hashes=h)
                    check = next((x for x in self.qbt.get('torrents/info') if x['hash']==h), None)
                    if check and check['state'] in STOPPED:
                        raise RuntimeError('resume not confirmed')
                self.qbt.post('torrents/removeTags', hashes=h, tags=TAG)
                check = next((x for x in self.qbt.get('torrents/info') if x['hash']==h), None)
                if check and TAG in {x.strip() for x in check.get('tags','').split(',')}:
                    raise RuntimeError('tag removal not confirmed')
                del self.state['torrents'][h]; self.save()
            elif t['state'] in CHECKING:
                self.qbt.post('torrents/stop', hashes=h)
                check = next((x for x in self.qbt.get('torrents/info') if x['hash']==h),None)
                if check and check['state'] not in STOPPED:
                    raise RuntimeError('stop not confirmed')
        if not busy or not self.pause_rechecks: return
        for h, t in torrents.items():
            if h in self.state['torrents'] or t['state'] not in CHECKING:
                continue
            if not re.fullmatch(r'[a-fA-F0-9]{40}|[a-fA-F0-9]{64}', h):
                continue
            # Existing marker without our durable record is NOT ownership.
            if TAG in {x.strip() for x in t.get('tags','').split(',')}: continue
            self.state['torrents'][h] = dict(added_on=t['added_on'])
            self.save()
            self.qbt.post('torrents/addTags', hashes=h, tags=TAG)
            fresh = next((x for x in self.qbt.get('torrents/info') if x['hash']==h),None)
            if not fresh or fresh['added_on'] != t['added_on'] or fresh['state'] not in CHECKING:
                # Someone stopped/re-added it between snapshot and mutation: do not start it later.
                self.state['torrents'].pop(h, None); self.save(); continue
            if TAG not in {x.strip() for x in fresh.get('tags','').split(',')}:
                raise RuntimeError('ownership tag not confirmed')
            self.qbt.post('torrents/stop', hashes=h)
            check = next((x for x in self.qbt.get('torrents/info') if x['hash']==h),None)
            if check and check['state'] not in STOPPED:
                raise RuntimeError('stop not confirmed')
    def qbt_tick(self, busy):
        for direction in ('download', 'upload'):
            try: self.limit(direction, busy)
            except Exception as exc: self.error(direction + '-limit', exc)
        try: self.torrent_tick(busy)
        except Exception as exc: self.error('rechecks', exc)
    def cleanup(self):
        for key in list(self.state['processes']):
            try: self.resume(key)
            except Exception as exc: self.error('resume-process', exc)
        self.qbt_tick(False)
        return not any(self.state[k] for k in ('processes','limits','torrents'))
    def frame(self, busy, wait):
        if not busy:
            self.cleanup()
            return wait(PERIOD)
        # Network requests occur while batch processes are stopped: latency cannot
        # accidentally extend a run slice. Round-robin grants EVERY job a slice.
        self.pause_all()
        self.qbt_tick(True)
        ready = sorted(int(k) for k, expected in self.state['processes'].items()
                       if (p := self.processes.inspect(int(k))) and identity(p) == expected
                       and p['state'] in ('T', 't'))
        if ready:
            chosen = next((pid for pid in ready if pid > self.last_pid), ready[0])
            self.last_pid = chosen
            self.resume(str(chosen))
        if wait(PERIOD * DUTY):
            self.cleanup(); return True
        self.pause_all()
        if wait(PERIOD * (1-DUTY)):
            self.cleanup(); return True
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--cleanup', action='store_true')
    parser.add_argument('--pause-rechecks', action='store_true')
    parser.add_argument('--batch-cgroup', action='append', default=[])
    parser.add_argument('--state-dir', default='/var/lib/chill-io-gate')
    parser.add_argument('--jellyfin-key-file', required=True)
    parser.add_argument('--qbt-url', default='http://127.0.0.1:8080/api/v2')
    args = parser.parse_args()
    key = Path(args.jellyfin_key_file).read_text().strip()
    if not key: parser.error('empty Jellyfin key')
    processes = Processes(args.batch_cgroup)
    jellyfin = HTTP('http://127.0.0.1:8096', {'X-Emby-Token': key})
    def busy():
        try: return active_sessions(jellyfin.get('Sessions'))
        except Exception: return True
    if not args.apply:
        print(json.dumps(dict(mode='dry-run', busy=busy(), batch_pids=[p['pid'] for p in processes.scan()])))
        return 0
    os.umask(0o077)
    state = Path(args.state_dir); state.mkdir(parents=True, exist_ok=True)
    with (state / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        controller = Controller(state/'state.json', processes, HTTP(args.qbt_url),
                                pause_rechecks=args.pause_rechecks)
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        clean = False
        try:
            if args.cleanup:
                return 0 if controller.cleanup() else 2
            # Recover previous owned mutations before accepting a fresh busy cycle.
            if not controller.cleanup():
                raise RuntimeError('prior ownership cleanup incomplete; retry on restart')
            while not stop.is_set():
                if controller.frame(busy(), stop.wait) or args.once: break
        finally:
            clean = controller.cleanup()
        return 0 if clean else 2


if __name__ == '__main__':
    try: sys.exit(main())
    except Exception as exc:
        print('IO gate aborted: ' + type(exc).__name__, file=sys.stderr)
        sys.exit(2)
