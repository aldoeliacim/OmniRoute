#!/usr/bin/env python3
"""After-import Spanish-tag monitor. Durable local jobs/outbox, explicit delivery ack.

No message delivery occurs here. Generic spa is NOT verified Latino dialect.
SQLite transactions couple scanned identities and pending notifications. Legacy
state.json is intentionally not trusted: its cursor may have skipped work.
"""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from latino_classification import classify, classify_tracks, self_test

STATE_DIR = '/var/lib/chill-latino-gate'
ROOTS = ['/chill/movies', '/chill/shows', '/var/lib/jellyfin/data/livetv/recordings']
VIDEO_EXT = {'.mkv', '.mp4', '.avi', '.m4v', '.mov', '.ts', '.wmv', '.mpg', '.mpeg'}
APPS = [
    ('sonarr', 'http://127.0.0.1:8989', 'v3', '/var/lib/sonarr/config.xml'),
    ('radarr', 'http://127.0.0.1:7878', 'v3', '/var/lib/radarr/config.xml'),
]
SILENT = {'OK', 'NO_APLICA'}

# One pending predicate for reconcile and scan/backlog. Source evidence counts
# are append-only history versions, NOT job lifecycle generations.
ACTIVE_JOB = '''(j.checked IS NULL OR j.checked != j.identity)
    AND NOT EXISTS (SELECT 1 FROM supersessions s
        WHERE s.path=j.path AND s.source_identity=j.identity AND s.app=j.origin
          AND s.source_generation=(SELECT generation FROM job_generations WHERE path=j.path)
          AND s.source_count=(SELECT count(*) FROM history_sources h
                              WHERE h.app=j.origin AND h.path=j.path))'''


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def fingerprint(path):
    s = os.stat(path)
    if not stat.S_ISREG(s.st_mode):
        raise ValueError('not a regular file')
    return ':'.join(str(x) for x in (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute('PRAGMA synchronous=FULL')
            self.conn.executescript('''
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    path TEXT PRIMARY KEY, origin TEXT NOT NULL,
                    identity TEXT NOT NULL, checked TEXT, attempted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS outbox (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS outbox_suppressions (
                    id TEXT PRIMARY KEY, reason TEXT NOT NULL, suppressed_at TEXT NOT NULL,
                    FOREIGN KEY(id) REFERENCES outbox(id));
                CREATE TABLE IF NOT EXISTS finding_queue (
                    id TEXT PRIMARY KEY, path TEXT NOT NULL, identity TEXT NOT NULL,
                    status TEXT NOT NULL, origin TEXT NOT NULL,
                    tmdb_id INTEGER, tvdb_id INTEGER, detected_at TEXT NOT NULL,
                    CHECK(tmdb_id IS NULL OR (typeof(tmdb_id)='integer' AND tmdb_id>0)),
                    CHECK(tvdb_id IS NULL OR (typeof(tvdb_id)='integer' AND tvdb_id>0)));
                CREATE TABLE IF NOT EXISTS queue_baseline (
                    path TEXT PRIMARY KEY, identity TEXT NOT NULL);
                -- Additive migration: original jobs, cursors and outbox are untouched.
                CREATE TABLE IF NOT EXISTS job_generations (
                    path TEXT PRIMARY KEY, generation INTEGER NOT NULL
                    CHECK(typeof(generation)='integer' AND generation>=0));
                INSERT OR IGNORE INTO job_generations SELECT path,0 FROM jobs;
                -- Cover ALL job writers, including reconciliation's transactional
                -- upsert and probing's identity update, not only Store.queue.
                CREATE TRIGGER IF NOT EXISTS jobs_generation_insert AFTER INSERT ON jobs
                BEGIN
                    INSERT INTO job_generations VALUES (NEW.path,0)
                    ON CONFLICT(path) DO UPDATE SET generation=generation+1;
                END;
                CREATE TRIGGER IF NOT EXISTS jobs_generation_update
                AFTER UPDATE OF identity,origin ON jobs
                WHEN OLD.identity IS NOT NEW.identity OR OLD.origin IS NOT NEW.origin
                BEGIN
                    UPDATE job_generations SET generation=generation+1 WHERE path=NEW.path;
                END;
                CREATE TABLE IF NOT EXISTS history_sources (
                    app TEXT NOT NULL, path TEXT NOT NULL, record TEXT NOT NULL,
                    PRIMARY KEY(app,path,record));
                CREATE TABLE IF NOT EXISTS supersessions (
                    path TEXT NOT NULL, source_identity TEXT NOT NULL,
                    app TEXT NOT NULL, source_count INTEGER NOT NULL,
                    source_generation INTEGER NOT NULL,
                    state TEXT NOT NULL CHECK(state='SUPERSEDED'),
                    successor_path TEXT NOT NULL, successor_identity TEXT NOT NULL,
                    source_job TEXT NOT NULL, evidence TEXT NOT NULL, created INTEGER NOT NULL,
                    PRIMARY KEY(path,source_identity,app,source_count,source_generation));
                CREATE TABLE IF NOT EXISTS reconciliation_attempts (
                    id INTEGER PRIMARY KEY, path TEXT NOT NULL, created INTEGER NOT NULL,
                    outcome TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS reconciliation_attempt_path
                    ON reconciliation_attempts(path,created);
                -- Only the deployed three-table baseline (or this final schema)
                -- is supported. Refuse unbound development-draft audit tables.
                SELECT source_generation FROM supersessions LIMIT 0;
                COMMIT;
            ''')
        except Exception:
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    def get_meta(self, key):
        row = self.conn.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key, value):
        with self.conn:
            self.conn.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)', (key, value))

    def queue(self, path, origin):
        try:
            identity = fingerprint(path)
        except FileNotFoundError:
            identity = 'missing'
        with self.conn:
            self.conn.execute('''INSERT INTO jobs(path,origin,identity) VALUES (?,?,?)
                ON CONFLICT(path) DO UPDATE SET identity=excluded.identity,
                origin=excluded.origin WHERE jobs.identity != excluded.identity''', (path, origin, identity))

    def pending(self, limit=20):
        return [dict(r) for r in self.conn.execute('''SELECT id,body FROM outbox o
            WHERE delivered=0 AND NOT EXISTS
              (SELECT 1 FROM outbox_suppressions s WHERE s.id=o.id)
            ORDER BY rowid LIMIT ?''', (limit,))]

    def activate_queue(self):
        """Freeze pre-existing jobs so the new queue contains only later file epochs."""
        if self.get_meta('queue:activated_at') is not None:
            return False
        activated = datetime.now(timezone.utc).isoformat()
        with self.conn:
            self.conn.execute('INSERT OR IGNORE INTO queue_baseline SELECT path,identity FROM jobs')
            self.conn.execute('INSERT INTO meta(key,value) VALUES (?,?)', ('queue:activated_at', activated))
        return True

    def queue_eligible(self, path, identity):
        row = self.conn.execute('SELECT identity FROM queue_baseline WHERE path=?', (path,)).fetchone()
        return row is None or row[0] != identity

    def enqueue_finding(self, *, item_id, path, identity, status, origin,
                        tmdb_id=None, tvdb_id=None, detected_at):
        if status not in {'SIN_ESPANOL', 'SOSPECHOSO', 'REVISAR_TAG'}:
            raise ValueError('only actionable findings belong in the artisan queue')
        if tmdb_id is not None and (type(tmdb_id) is not int or tmdb_id <= 0):
            raise ValueError('tmdb_id must be a positive integer or null')
        if tvdb_id is not None and (type(tvdb_id) is not int or tvdb_id <= 0):
            raise ValueError('tvdb_id must be a positive integer or null')
        with self.conn:
            cursor = self.conn.execute('''INSERT OR IGNORE INTO finding_queue
                (id,path,identity,status,origin,tmdb_id,tvdb_id,detected_at)
                VALUES (?,?,?,?,?,?,?,?)''',
                (item_id, path, identity, status, origin, tmdb_id, tvdb_id, detected_at))
        return cursor.rowcount == 1

    def export_findings(self, target):
        """Materialise the durable queue as JSONL, atomically, with one .bak."""
        target = Path(target)
        parent = target.parent
        if not parent.is_dir():
            raise RuntimeError(f'queue directory missing: {parent}')
        rows = self.conn.execute('''SELECT id,path,tmdb_id,tvdb_id,detected_at,status,origin
            FROM finding_queue ORDER BY detected_at,id''').fetchall()
        payload = ''.join(json.dumps({
            'id': row['id'], 'path': row['path'],
            'tmdb': row['tmdb_id'], 'tvdb': row['tvdb_id'],
            'fecha': row['detected_at'], 'status': row['status'], 'origin': row['origin'],
        }, ensure_ascii=False, sort_keys=True) + '\n' for row in rows).encode('utf-8')
        if target.exists() and target.read_bytes() == payload:
            return len(rows)
        temporary = target.with_name(f'.{target.name}.tmp-{os.getpid()}')
        try:
            with temporary.open('xb') as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            directory = parent.stat()
            os.chmod(temporary, 0o660)
            try:
                os.chown(temporary, directory.st_uid, directory.st_gid)
            except PermissionError:
                pass
            if target.exists():
                backup = target.with_name(target.name + '.bak')
                shutil.copy2(target, backup)
                with backup.open('rb') as handle:
                    os.fsync(handle.fileno())
            os.replace(temporary, target)
            descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            if temporary.exists():
                temporary.unlink()
        return len(rows)

    def ack(self, ids):
        if not isinstance(ids, list) or any(not isinstance(x, str) or len(x) != 64 or any(c not in '0123456789abcdef' for c in x) for x in ids):
            raise ValueError('ack expects a JSON array of SHA256 notification IDs')
        with self.conn:
            for item in ids:
                if self.conn.execute('UPDATE outbox SET delivered=1 WHERE id=?', (item,)).rowcount != 1:
                    raise ValueError('unknown notification ID')

    def migrate_spool(self, spool):
        """Import exact unread legacy bytes once; never truncate or rename source.

        Accept append-only legacy writers for recovery, reject truncation/rewrite.
        Stop old writers/consumer during deployment; they do not share our lock.
        """
        p = Path(spool)
        if not p.exists():
            return
        raw = p.read_bytes()
        key = 'legacy:' + str(p.resolve())
        saved = json.loads(self.get_meta(key) or '{"size":0,"hash":null}')
        offset = saved['size']
        if len(raw) < offset or (offset and hashlib.sha256(raw[:offset]).hexdigest() != saved['hash']):
            raise RuntimeError('legacy spool changed non-append-only; restore backup and review')
        if len(raw) == offset:
            return
        body = raw[offset:].decode('utf-8')  # fail closed rather than discard undecodable bytes
        item = digest(key + ':' + str(offset) + ':' + body)
        with self.conn:
            self.conn.execute('INSERT OR IGNORE INTO outbox(id,body) VALUES (?,?)', (item, body))
            self.conn.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                              (key, json.dumps({'size':len(raw),'hash':hashlib.sha256(raw).hexdigest()})))


def parse_dt(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('history timestamp must have an explicit timezone')
    return result.astimezone(timezone.utc)


def api_key(config):
    key = ET.parse(config).findtext('ApiKey')
    if not key:
        raise ValueError('missing API key')
    return key


def http_json(url, key):
    request = urllib.request.Request(url, headers={'X-Api-Key': key})
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.load(response)


def discover_history(store, name, base, ver, key, max_pages=1000, page_size=100):
    """Commit discovery only after a COMPLETE app history window.

    Overlap boundary timestamp deliberately: multiple imports can share a date.
    Any malformed/truncated/failed page or budget exhaustion aborts this app's
    cursor. Other apps have independent cursors. Raise cap for huge first-run
    recovery; never silently discard an older window to fit the cap.
    """
    cursor = store.get_meta('cursor:' + name)
    since = parse_dt(cursor) if cursor else None
    newest = since
    paths = set()
    sources = []
    previous = None
    total_before = None
    for page in range(1, max_pages + 1):
        url = (f'{base}/api/{ver}/history?page={page}&pageSize={page_size}'
               '&sortKey=date&sortDirection=descending&eventType=3')
        data = http_json(url, key)
        if not isinstance(data, dict) or not isinstance(data.get('records'), list) or type(data.get('totalRecords')) is not int or data['totalRecords'] < 0:
            raise RuntimeError('malformed history response')
        total = data['totalRecords']
        # Offset pagination cannot be trusted when rows disappear mid-fetch.
        # Restart the unchanged window on the next tick, rather than skipping.
        if total_before is not None and total != total_before:
            raise RuntimeError('history changed during pagination; retry unchanged cursor')
        total_before = total
        records = data['records']
        # Validate even the final page before either end-of-window exit.
        expected = min(page_size, max(0, total - (page - 1) * page_size))
        if len(records) != expected:
            raise RuntimeError('history page cardinality does not match declared total')
        crossed = False
        for record in records:
            ts = parse_dt(record['date'])
            if previous is not None and ts > previous:
                raise RuntimeError('history not date-descending')
            previous = ts
            if since and ts < since:
                crossed = True
                break
            newest = max(newest, ts) if newest else ts
            path = (record.get('data') or {}).get('importedPath')
            if not isinstance(path, str) or not os.path.isabs(path):
                raise RuntimeError('import history record missing absolute importedPath')
            paths.add(path)
            sources.append(history_projection(record))
        if crossed or page * page_size >= total:
            break
    else:
        raise RuntimeError(f'history budget exhausted ({max_pages} pages); cursor preserved; increase --max-pages')
    # Each job is durable before the discovery cursor commits. A crash here only
    # causes harmless rediscovery; probe completion is an independent transaction.
    for path in sorted(paths):
        store.queue(path, name)
    with store.conn:
        for record in sources:
            remember_history(store, name, record)
    if newest:
        store.set_meta('cursor:' + name, newest.isoformat())


def history_projection(record):
    """Retain native source evidence, including malformed IDs, without release metadata."""
    result = {k: record.get(k) for k in
              ('id', 'date', 'eventType', 'episodeId', 'seriesId', 'movieId')}
    data = record.get('data') or {}
    result['data'] = {k: data.get(k) for k in ('importedPath', 'fileId')}
    return result


def remember_history(store, app, record):
    # Caller owns the transaction. Immutable snapshots: never replace conflicting IDs.
    record = history_projection(record)
    store.conn.execute('INSERT OR IGNORE INTO history_sources VALUES (?,?,?)',
                       (app, record['data']['importedPath'], json.dumps(record, sort_keys=True)))


def retained_history(base, ver, key, max_pages=1000, page_size=100, query=''):
    """Read a complete bounded retained-history window, independent of scan cursors."""
    result = []
    seen_ids = set()
    total_before = previous = None
    for page in range(1, max_pages + 1):
        data = http_json(f'{base}/api/{ver}/history?page={page}&pageSize={page_size}'
                         f'&sortKey=date&sortDirection=descending&eventType=3{query}', key)
        if (not isinstance(data, dict) or not isinstance(data.get('records'), list)
                or type(data.get('totalRecords')) is not int or data['totalRecords'] < 0):
            raise RuntimeError('malformed retained history')
        total = data['totalRecords']
        if total_before is not None and total != total_before:
            raise RuntimeError('retained history changed during pagination')
        total_before = total
        if len(data['records']) != min(page_size, max(0, total - (page - 1) * page_size)):
            raise RuntimeError('retained history page cardinality mismatch')
        for record in data['records']:
            record_id = json.dumps(record.get('id'), sort_keys=True)
            if record_id in seen_ids:
                raise RuntimeError('duplicate retained history ID; incomplete window')
            seen_ids.add(record_id)
            ts = parse_dt(record['date'])
            if previous is not None and ts > previous:
                raise RuntimeError('retained history not date-descending')
            previous = ts
            result.append(history_projection(record))
        if page * page_size >= total:
            return result
    raise RuntimeError('retained history budget exhausted; no backfill committed')


def backfill_history(store, app, base, ver, key, max_pages=1000, page_size=100):
    """Legacy jobs have NO Arr IDs. Attach only exact-path retained import records.

    No jobs/cursors/outbox updates, inventory, probes or filename inference. All
    pages must validate before any source is attached; ambiguity is retained.
    """
    records = retained_history(base, ver, key, max_pages, page_size)
    paths = {r[0] for r in store.conn.execute(
        "SELECT path FROM jobs WHERE origin=? AND identity='missing'", (app,))}
    matched = 0
    with store.conn:
        for record in records:
            if record['data']['importedPath'] in paths:
                remember_history(store, app, record)
                matched += 1
    return matched


def native_id(value):
    if type(value) is not int or value <= 0:
        raise ValueError('missing or invalid native identity')
    return value


def source_identity(app, record, path):
    native_id(record['id'])
    parse_dt(record['date'])
    if record['eventType'] not in ('downloadFolderImported', 3):
        raise ValueError('source is not an import history record')
    if record['data']['importedPath'] != path:
        raise ValueError('source imported path mismatch')
    if app == 'sonarr':
        return native_id(record['episodeId']), native_id(record['seriesId'])
    if app == 'radarr':
        return native_id(record['movieId']), None
    raise ValueError('unsupported source app')


def require_missing(path):
    try:
        os.stat(path)
    except FileNotFoundError:
        return
    raise ValueError('original source still exists')


def current_arr_file(app, base, ver, key, entity_id, parent_id):
    """Only native entity -> current file ID -> file resource; no search by name."""
    entity_route, file_route = ('episode', 'episodefile') if app == 'sonarr' else ('movie', 'moviefile')
    entity = http_json(f'{base}/api/{ver}/{entity_route}/{entity_id}', key)
    if native_id(entity.get('id')) != entity_id or entity.get('hasFile') is not True:
        raise ValueError('current entity identity/file mismatch')
    file_id = native_id(entity.get(entity_route + 'FileId'))
    current = http_json(f'{base}/api/{ver}/{file_route}/{file_id}', key)
    if native_id(current.get('id')) != file_id:
        raise ValueError('current file identity mismatch')
    if app == 'sonarr':
        if native_id(entity.get('seriesId')) != parent_id or native_id(current.get('seriesId')) != parent_id:
            raise ValueError('current series identity mismatch')
    elif native_id(current.get('movieId')) != entity_id:
        raise ValueError('current movie file owner mismatch')
    path = current.get('path')
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError('current file path must be absolute')
    if app == 'radarr' and entity.get('movieFile') is not None:
        nested = entity['movieFile']
        if (native_id(nested.get('id')) != file_id or native_id(nested.get('movieId')) != entity_id
                or nested.get('path') != path):
            raise ValueError('embedded current movie file mismatch')
    return {'entity_id': entity_id, 'parent_id': parent_id, 'file_id': file_id, 'path': path}


def reconcile_pending(store, limit, apps, max_pages=1000):
    """Explicit bounded reconciliation, never called by scan/backlog or notifier.

    Only discovery-time missing Arr jobs qualify. A failure leaves the original
    job/error untouched, logs a separate attempt, and rotates behind other work.
    Success is a durable SUPERSEDED relation, NOT an OK/audio assessment.
    """
    if type(limit) is not int or limit <= 0:
        raise ValueError('reconciliation limit must be positive')
    settings = {name: (base, ver, key) for name, base, ver, key in apps}
    rows = store.conn.execute(f'''SELECT j.*,
        (SELECT generation FROM job_generations WHERE path=j.path) AS source_generation
        FROM jobs j
        WHERE j.origin IN ('sonarr','radarr') AND j.identity='missing'
          AND {ACTIVE_JOB}
        ORDER BY COALESCE((SELECT MAX(a.created) FROM reconciliation_attempts a WHERE a.path=j.path),0),j.rowid
        LIMIT ?''', (limit,)).fetchall()
    errors = 0
    for row in rows:
        row = dict(row)
        generation = row.pop('source_generation')
        path, app = row['path'], row['origin']
        try:
            if generation is None:
                raise ValueError('source job generation missing')
            require_missing(path)
            sources = [json.loads(r[0]) for r in store.conn.execute(
                'SELECT record FROM history_sources WHERE app=? AND path=? ORDER BY record', (app, path))]
            if not sources:
                raise ValueError('no native source evidence; explicit history backfill required')
            identities = {source_identity(app, r, path) for r in sources}
            if len(identities) != 1:
                raise ValueError('ambiguous native entities for original path')
            entity_id, parent_id = identities.pop()
            base, ver, key = settings[app]
            # Reject invalid/missing current native files before costly history
            # walks. This is only a negative gate; success still needs all fresh
            # history evidence and the unchanged final identity/local rechecks.
            current = current_arr_file(app, base, ver, key, entity_id, parent_id)
            # A filtered entity lookup cannot prove that this literal path has
            # no OTHER native owners since backfill. Require a fresh complete
            # app-wide source set before the narrower retained-ID recheck.
            retained = retained_history(base, ver, key, max_pages=max_pages)
            live_sources = sorted(
                (r for r in retained if r['data']['importedPath'] == path),
                key=lambda r: json.dumps(r, sort_keys=True))
            if live_sources != sources:
                raise ValueError('complete path history changed; explicit backfill required')
            query = f'&episodeId={entity_id}' if app == 'sonarr' else f'&movieIds={entity_id}'
            live = retained_history(base, ver, key, max_pages=max_pages, query=query)
            for source in sources:
                matches = [r for r in live if r['id'] == source['id']]
                if len(matches) != 1 or matches[0] != source:
                    raise ValueError('source history record absent, ambiguous or changed')
            successor = current['path']
            if successor == path:
                raise ValueError('Arr still points to original path')
            identity = fingerprint(successor)
            if current_arr_file(app, base, ver, key, entity_id, parent_id) != current:
                raise ValueError('current Arr identity changed during reconciliation')
            evidence = json.dumps({'app': app, 'base': base, 'version': ver,
                                   'sources': sources, 'current': current}, sort_keys=True)
            # Never use Store.queue here: its context manager would commit early.
            # Acquire DB write lock before final local checks and both inserts.
            with store.conn:
                store.conn.execute('BEGIN IMMEDIATE')
                latest = store.conn.execute('SELECT * FROM jobs WHERE path=?', (path,)).fetchone()
                if latest is None or dict(latest) != row:
                    raise ValueError('source job changed during reconciliation')
                latest_generation = store.conn.execute(
                    'SELECT generation FROM job_generations WHERE path=?', (path,)).fetchone()
                if latest_generation is None or latest_generation[0] != generation:
                    raise ValueError('source job generation changed during reconciliation')
                latest_sources = [json.loads(r[0]) for r in store.conn.execute(
                    'SELECT record FROM history_sources WHERE app=? AND path=? ORDER BY record', (app, path))]
                if latest_sources != sources:
                    raise ValueError('source history changed during reconciliation')
                require_missing(path)
                if fingerprint(successor) != identity:
                    raise ValueError('current file changed during reconciliation')
                store.conn.execute('''INSERT INTO jobs(path,origin,identity) VALUES (?,?,?)
                    ON CONFLICT(path) DO UPDATE SET identity=excluded.identity,
                    origin=excluded.origin WHERE jobs.identity != excluded.identity''',
                                   (successor, app, identity))
                store.conn.execute('INSERT INTO supersessions VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                   (path, row['identity'], app, len(sources), generation, 'SUPERSEDED', successor, identity,
                                    json.dumps(row, sort_keys=True), evidence, time.time_ns()))
                store.conn.execute('INSERT INTO reconciliation_attempts(path,created,outcome,detail) VALUES (?,?,?,?)',
                                   (path, time.time_ns(), 'SUPERSEDED', 'native identity and current regular file confirmed'))
        except Exception as exc:
            errors += 1
            # Keep network URLs/credentials out of failure details and never touch
            # pre-existing ERROR bodies or delivery bits. SQLite errors may abort
            # this attempt log too: propagate rather than claim a successful run.
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            with store.conn:
                store.conn.execute('INSERT INTO reconciliation_attempts(path,created,outcome,detail) VALUES (?,?,?,?)',
                                   (path, time.time_ns(), 'UNRESOLVED', detail))
            print(f'reconciliation unresolved: {detail}', file=sys.stderr)
    print(f'reconciliation_attempted={len(rows)} superseded={len(rows)-errors} unresolved={errors}', file=sys.stderr)
    return 1 if errors else 0


def discover_manual(store, roots, max_entries=1000000):
    """Metadata inventory, not local-time find filtering. No mtime cursor to lose.

    Covers preserved timestamps, renames, in-place rewrites and same-path imports.
    Fingerprints avoid re-probing unchanged files. Add ALL actual video roots via
    repeatable --root; roots missing/unreadable are errors, not empty successes.
    """
    count = 0
    def failed(error):
        raise error
    for root in roots:
        if not Path(root).is_dir():
            raise RuntimeError(f'library root missing: {root}')
        for directory, dirs, files in os.walk(root, onerror=failed, followlinks=False):
            dirs.sort()
            for name in sorted(files):
                count += 1
                if count > max_entries:
                    raise RuntimeError('manual inventory budget exhausted; raise --max-entries')
                if Path(name).suffix.lower() in VIDEO_EXT:
                    store.queue(os.path.join(directory, name), 'manual')


class ExternalIdResolver:
    """Resolve a media path to the owning Radarr TMDB or Sonarr TVDB id."""
    def __init__(self, apps):
        self.apps = {name: (base, ver, key) for name, base, ver, key in apps}
        self.catalogs = {}

    def catalog(self, app):
        if app in self.catalogs:
            return self.catalogs[app]
        if app not in self.apps:
            self.catalogs[app] = []
            return []
        base, ver, key = self.apps[app]
        route, external = ('movie', 'tmdbId') if app == 'radarr' else ('series', 'tvdbId')
        data = http_json(f'{base}/api/{ver}/{route}', key)
        if not isinstance(data, list):
            raise RuntimeError(f'malformed {app} catalog')
        rows = []
        for item in data:
            root, value = item.get('path'), item.get(external)
            if isinstance(root, str) and os.path.isabs(root) and type(value) is int and value > 0:
                rows.append((os.path.normpath(root), value))
        self.catalogs[app] = rows
        return rows

    def resolve(self, path, preferred=None):
        path = os.path.normpath(path)
        order = [preferred] if preferred in self.apps else []
        order.extend(app for app in ('radarr', 'sonarr') if app in self.apps and app not in order)
        candidates = []
        for app in order:
            for root, value in self.catalog(app):
                try:
                    inside = os.path.commonpath((path, root)) == root
                except ValueError:
                    inside = False
                if inside:
                    candidates.append((len(root), app, value))
        if not candidates:
            return {'tmdb': None, 'tvdb': None}
        candidates.sort(reverse=True)
        length, app, value = candidates[0]
        if any(other_length == length and (other_app, other_value) != (app, value)
               for other_length, other_app, other_value in candidates[1:]):
            raise RuntimeError('ambiguous arr ownership for media path')
        return {'tmdb': value if app == 'radarr' else None,
                'tvdb': value if app == 'sonarr' else None}


def scan_pending(store, limit, probe=classify, queue=None, resolver=None):
    rows = store.conn.execute(f'''SELECT j.* FROM jobs j
        WHERE {ACTIVE_JOB}
        ORDER BY j.attempted, j.rowid LIMIT ?''', (limit,)).fetchall()
    errors = 0
    for row in rows:
        path = row['path']
        # Attempts survive crashes, and failed probes rotate behind other jobs.
        with store.conn:
            store.conn.execute('UPDATE jobs SET attempted=? WHERE path=?', (time.time_ns(), path))
        try:
            before = fingerprint(path)
            status, detail = probe(path)
            after = fingerprint(path)
            if before != after:
                raise RuntimeError('file changed during probe; retry')
        except Exception as exc:
            status, detail = 'ERROR', type(exc).__name__ + ': ' + str(exc)
            before = row['identity']
            # Never publish an assessment of a version that changed mid-probe.
            if isinstance(exc, RuntimeError) and str(exc).startswith('file changed during probe'):
                errors += 1
                continue
        if status not in SILENT | {'SIN_ESPANOL','SOSPECHOSO','REVISAR_TAG','ERROR'}:
            raise ValueError('unknown classifier result')
        if status == 'ERROR':
            errors += 1
        item = digest(path + '\0' + before + '\0' + status)
        body = ('GUARDIA LATINO — revision de etiquetas (no verifica dialecto)\n'
                f'{status}: {path}\nOrigen: {row["origin"]}\n{detail}')
        publish = status not in SILENT and (not queue or store.queue_eligible(path, before))
        with store.conn:
            if publish:
                store.conn.execute('INSERT OR IGNORE INTO outbox(id,body) VALUES (?,?)', (item, body))
            if status != 'ERROR':
                store.conn.execute('UPDATE jobs SET identity=?, checked=? WHERE path=?', (before, before, path))
        if (queue and status in {'SIN_ESPANOL', 'SOSPECHOSO', 'REVISAR_TAG'}
                and store.queue_eligible(path, before)):
            ids = {'tmdb': None, 'tvdb': None}
            if resolver is not None:
                try:
                    ids = resolver(path, row['origin'])
                except Exception as exc:
                    print(f'external id unresolved for finding ({type(exc).__name__})', file=sys.stderr)
            store.enqueue_finding(
                item_id=item, path=path, identity=before, status=status,
                origin=row['origin'], tmdb_id=ids.get('tmdb'), tvdb_id=ids.get('tvdb'),
                detected_at=datetime.now(timezone.utc).isoformat(),
            )
    if queue:
        count = store.export_findings(queue)
        print(f'artisan_queue={count}', file=sys.stderr)
    print(f'checked={len(rows)} probe_errors={errors}', file=sys.stderr)
    return 1 if errors else 0


def positive(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError('must be positive')
    return n


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?',
                        choices=['scan','backlog','backfill-history','reconcile','peek','ack','migrate'], default='scan')
    parser.add_argument('--state-dir', default=STATE_DIR)
    parser.add_argument('--spool', help='legacy spool to import, NEVER append or drain')
    parser.add_argument('--queue', help='materialised artisan JSONL queue (explicit opt-in)')
    parser.add_argument('--root', action='append', help='repeat for each current video library root')
    parser.add_argument('--max-files', type=positive, default=400)
    parser.add_argument('--max-pages', type=positive, default=1000)
    parser.add_argument('--max-entries', type=positive, default=1000000)
    parser.add_argument('--limit', type=positive, default=20)
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    state_dir = Path(args.state_dir)
    db = state_dir / 'state.sqlite3'
    # Delivery never creates a DB implicitly: missing DB is an operational error.
    if args.command == 'peek':
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            rows = conn.execute('''SELECT id,body FROM outbox o WHERE delivered=0
                AND NOT EXISTS (SELECT 1 FROM outbox_suppressions s WHERE s.id=o.id)
                ORDER BY rowid LIMIT ?''', (args.limit,))
            print(json.dumps([{'id':r[0],'body':r[1]} for r in rows], ensure_ascii=False))
        return 0
    if args.command in ('ack', 'backlog', 'backfill-history', 'reconcile') and not db.exists():
        raise RuntimeError('state DB missing; refusing implicit initialization')
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / 'scan.lock').open('a') as lock:
        # ack uses only SQLite's brief transaction, not the whole scanning lock.
        if args.command != 'ack':
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        store = Store(db)
        try:
            if args.command == 'ack':
                ids = json.load(sys.stdin)
                store.ack(ids)
                print(json.dumps({'acked': ids}))
                return 0
            if args.queue and store.activate_queue():
                baseline = store.conn.execute('SELECT count(*) FROM queue_baseline').fetchone()[0]
                print(f'artisan_queue_baseline={baseline}', file=sys.stderr)
            if args.command == 'backlog':
                # A single bounded probe batch: no Arr access, discovery, spool
                # migration, implicit reconciliation, sends or acknowledgments.
                return scan_pending(store, args.max_files, queue=args.queue)
            if args.command in ('backfill-history', 'reconcile'):
                errors = 0
                apps = []
                for name, base, ver, config in APPS:
                    try:
                        key = api_key(config)
                        if args.command == 'backfill-history':
                            matched = backfill_history(store, name, base, ver, key, args.max_pages)
                            print(f'{name}: history_sources_matched={matched}', file=sys.stderr)
                        else:
                            apps.append((name, base, ver, key))
                    except Exception as exc:
                        print(f'{name}: {args.command} failed ({type(exc).__name__})', file=sys.stderr)
                        errors += 1
                if args.command == 'reconcile':
                    errors += reconcile_pending(store, args.max_files, apps, args.max_pages)
                return 1 if errors else 0
            store.migrate_spool(args.spool or state_dir / 'spool.txt')
            if args.command == 'migrate':
                return 0
            errors = 0
            apps = []
            for name, base, ver, config in APPS:
                try:
                    key = api_key(config)
                    apps.append((name, base, ver, key))
                    discover_history(store, name, base, ver, key, args.max_pages)
                except Exception as exc:
                    # Do not print API URLs/headers/keys in errors.
                    print(f'{name}: discovery failed ({type(exc).__name__}): {str(exc)[:200]}', file=sys.stderr)
                    errors += 1
            try:
                discover_manual(store, args.root or ROOTS, args.max_entries)
            except Exception as exc:
                print(f'manual discovery failed: {exc}', file=sys.stderr)
                errors += 1
            resolver = ExternalIdResolver(apps)
            return max(bool(errors), scan_pending(
                store, args.max_files, queue=args.queue, resolver=resolver.resolve))
        finally:
            store.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print(f'chill-latino-gate failed: {type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)
