#!/usr/bin/env python3
"""Read-only native huitecoya health checks. 0+empty stdout healthy; 1 problems.

Probe errors are findings, never an empty successful check. No notifications,
restarts, limit changes, cleanup or destructive storage runbooks are executed.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET

SERVICES = ('chill-portal','chill-studio','chill-payments','jellyfin','prowlarr',
            'radarr','sonarr','qbittorrent','seerr','bazarr','jfa-go','chill-io-gate')
APPS = (('radarr',7878,'v3'),('sonarr',8989,'v3'),('prowlarr',9696,'v1'))


def run_command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError(f'{args[0]} exited {result.returncode}')
    return result.stdout.strip()


def get_json(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=8) as response:
        # Existing money-path contract is HTTP 200, not a specific JSON schema.
        if response.status != 200:
            raise RuntimeError(f'HTTP {response.status}')
        if url.endswith('/healthz'):
            return {'ok':True}
        return json.load(response)


def read_key(path):
    key = ET.parse(path).findtext('ApiKey')
    if not key:
        raise ValueError('API key missing')
    return key


def percentage(text):
    value = int(text.strip().removesuffix('%'))
    if not 0 <= value <= 100:
        raise ValueError('invalid percentage')
    return value


def dedicated(path):
    if not isinstance(path, str) or not path.startswith('/'):
        return False
    # resolve catches symlink escapes and path-prefix lookalikes.
    return Path(path).resolve().is_relative_to(Path('/downloads').resolve())


def check_health(run=run_command, get=get_json, key_reader=read_key):
    issues = []
    def check(label, fn):
        try:
            fn()
        except Exception as exc:
            # Do not expose response content, API-key-bearing URLs, or headers.
            issues.append(f'{label}: probe failed ({type(exc).__name__})')
    def failed_units():
        text = run(['systemctl','--failed','--no-legend','--no-pager','--plain'])
        if text:
            issues.append('failed units: ' + ' '.join(line.split()[0] for line in text.splitlines()))
    check('systemctl failed units', failed_units)
    for service in SERVICES:
        def active(service=service):
            if run(['systemctl','is-active',service]).strip() != 'active':
                issues.append(f'{service} NOT active')
        check(service, active)
    def docker():
        # Retired romm/kptv containers are NOT expected on the native host.
        unhealthy = run(['docker','ps','--filter','health=unhealthy','--format','{{.Names}}'])
        if unhealthy:
            issues.append('docker unhealthy: ' + unhealthy.replace('\n',' '))
    check('docker', docker)
    def payments():
        if get('http://127.0.0.1:8091/healthz') != {'ok':True}:
            raise ValueError('unexpected healthz result')
    check('payments /healthz', payments)
    # The controller is playback-dependent, not a permanent upload ceiling.
    # Only current, validated idle evidence grants the idle-baseline exemption.
    policy = {'busy': True, 'maximum': 5242880}
    def playback_policy():
        maximum = int(os.environ.get('CHILL_QBT_MAX_UPLOAD', '5242880'))
        if maximum <= 0:
            raise ValueError('invalid busy ceiling')
        maximum = min(maximum, 5242880)  # an override cannot weaken the gate CAP
        command = ['systemctl','show','chill-io-gate.service',
                   '--property=ActiveState,SubState,MainPID']
        snapshot = run(command)
        unit = dict(line.split('=',1) for line in snapshot.splitlines())
        pid = int(unit['MainPID'])
        if unit['ActiveState'] != 'active' or unit['SubState'] != 'running' or pid <= 0:
            raise ValueError('IO controller not running')
        proc = Path('/proc') / str(pid)
        if '0::/system.slice/chill-io-gate.service' not in (proc/'cgroup').read_text().splitlines():
            raise ValueError('IO controller cgroup mismatch')
        argv = (proc/'cmdline').read_text().strip('\0').split('\0')
        legacy = '/usr/local/bin/chill_io_gate.py' in argv and '--apply' not in argv
        staged = any(arg.startswith('/nix/store/') and Path(arg).name == 'chill_io_gate.py'
                     for arg in argv) and '--apply' in argv
        if not (legacy or staged):
            raise ValueError('unexpected IO controller process')
        ledger = None
        try:
            ledger = json.loads(Path('/var/lib/chill-io-gate/state.json').read_text())
            if not isinstance(ledger,dict):
                raise ValueError('invalid IO ownership ledger')
        except FileNotFoundError:
            # Neither the legacy gate nor a fresh, never-busy new gate has a
            # ledger. ENOENT is that documented empty state; unreadable/corrupt
            # existing state is NOT empty. Live process + Sessions still required.
            pass
        if ledger is not None:
            if (not isinstance(ledger,dict) or ledger.get('version') != 1
                    or any(not isinstance(ledger.get(k),dict) for k in ('processes','limits','torrents'))):
                raise ValueError('invalid IO ownership ledger')
            for direction, entry in ledger['limits'].items():
                if (direction not in ('upload','download') or not isinstance(entry,dict)
                        or type(entry.get('prior')) is not int or entry['prior'] < 0
                        or type(entry.get('applied')) is not int or not 0 < entry['applied'] <= 5242880
                        or type(entry.get('confirmed')) is not bool):
                    raise ValueError('invalid owned transfer limit')
                if direction == 'upload' and entry['confirmed']:
                    maximum = min(maximum, entry['applied'])
        key = Path('/etc/chill-secrets/jellyfin-key').read_text().strip()
        if not key: raise ValueError('Jellyfin key missing')
        sessions = get('http://127.0.0.1:8096/Sessions',headers={'X-Emby-Token':key})
        if not isinstance(sessions,list): raise ValueError('invalid Sessions response')
        busy = False
        for row in sessions:
            if not isinstance(row,dict) or not ('Id' in row or 'NowPlayingItem' in row):
                raise ValueError('invalid session row')
            item, play = row.get('NowPlayingItem'), row.get('PlayState',{})
            if ((item is not None and not isinstance(item,dict)) or not isinstance(play,dict)
                    or ('IsPaused' in play and type(play['IsPaused']) is not bool)):
                raise ValueError('invalid playback state')
            busy = busy or bool(item) and play.get('IsPaused') is not True
        if run(command) != snapshot:
            raise ValueError('IO controller changed during probe')
        if not busy and ledger and any(ledger[k] for k in ('processes','limits','torrents')):
            raise ValueError('idle IO ownership cleanup pending')
        policy.update(busy=busy, maximum=maximum)
    check('IO playback/controller policy', playback_policy)
    def transfer():
        # Both are read-only; compare effective and configured limits so an
        # alternative-speed mode cannot conceal a broken normal-mode cap.
        data = get('http://127.0.0.1:8080/api/v2/transfer/info')
        effective = data['up_rate_limit']
        configured = get('http://127.0.0.1:8080/api/v2/transfer/uploadLimit')
        for label, limit in (('effective',effective),('configured',configured)):
            if type(limit) is not int or limit < 0:
                raise ValueError('invalid qBt limit')
            if policy['busy'] and (limit == 0 or limit > policy['maximum']):
                issues.append(f'qBittorrent upload limit drifted: {label} {limit} B/s '
                              f'(busy/unknown maximum {policy["maximum"]}; unlimited forbidden)')
    check('qBittorrent transfer limits', transfer)
    def preferences():
        data = get('http://127.0.0.1:8080/api/v2/app/preferences')
        if not isinstance(data, dict) or not isinstance(data.get('save_path'),str) or type(data.get('temp_path_enabled')) is not bool:
            raise ValueError('malformed preferences')
        if not dedicated(data['save_path']):
            issues.append('qBittorrent save_path off dedicated disk: ' + data['save_path'])
        if data['temp_path_enabled']:
            if not isinstance(data.get('temp_path'), str):
                raise ValueError('missing temp_path')
            if not dedicated(data['temp_path']):
                issues.append('qBittorrent temp_path off dedicated disk: ' + data['temp_path'])
    check('qBittorrent app/preferences', preferences)
    def mount():
        if run(['findmnt','-rn','--mountpoint','/downloads','-o','TARGET']) != '/downloads':
            issues.append('/downloads NOT mounted')
    check('/downloads mount', mount)
    for mountpoint, threshold, label in (('/chill',92,'/chill'),('/',90,'/ (root)'),('/downloads',85,'/downloads')):
        def disk(mountpoint=mountpoint, threshold=threshold, label=label):
            text = run(['df','--output=pcent',mountpoint])
            value = percentage(text.splitlines()[-1])
            if value >= threshold:
                issues.append(f'{label} at {value}%')
        check(f'df {mountpoint}', disk)
    def journal():
        lines = run(['journalctl','--since','10 min ago','-p','err','--no-pager','--quiet','-o','cat']).splitlines()
        if len(lines) > 40:
            issues.append(f'journal: {len(lines)} error lines in 10min')
    check('journal', journal)
    for name, port, version in APPS:
        def arr(name=name, port=port, version=version):
            key = key_reader(f'/var/lib/{name}/config.xml')
            if not key:
                raise ValueError('API key missing')
            rows = get(f'http://127.0.0.1:{port}/api/{version}/health', headers={'X-Api-Key':key})
            if not isinstance(rows, list):
                raise ValueError('health response must be an array')
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get('type'),str) or not isinstance(row.get('message'),str):
                    raise ValueError('malformed health row')
                # Known warnings remain deferred; hard indexer errors are real.
                if row['type'].lower() == 'error':
                    issues.append(f'{name} ERROR: {row["message"]}')
        check(f'{name} health', arr)
    for pool in ('chill','scratch'):
        def health(pool=pool):
            value = run(['zpool','list','-H','-o','health',pool])
            if not value:
                raise ValueError('pool missing')
            if value != 'ONLINE':
                issues.append(f'{pool} pool health={value}; inspect before any recovery/deletion')
        check(f'zpool {pool} health', health)
        def capacity(pool=pool):
            value = percentage(run(['zpool','list','-H','-o','cap',pool]))
            if value >= 85:
                issues.append(f'{pool} pool CAP {value}%')
        check(f'zpool {pool} capacity', capacity)
    def snapshots():
        rows = run(['zfs','get','-rHp','-o','value','usedbysnapshots','chill']).splitlines()
        if not rows:
            raise ValueError('snapshot accounting missing')
        values = [int(x) for x in rows]
        if any(x < 0 for x in values):
            raise ValueError('invalid snapshot accounting')
        total = sum(values)
        if total > 1099511627776:
            issues.append(f'chill snapshots holding {total // 1073741824}GiB; review retention (not assumed reclaimable)')
    check('zfs snapshot accounting', snapshots)
    return issues


def main():
    issues = check_health()
    if issues:
        print('CHILL MONITOR — huitecoya issues detected:')
        print('\n'.join(issues))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
