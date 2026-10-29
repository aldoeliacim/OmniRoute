#!/usr/bin/env python3
"""Write a consistent private SQLite and encryption-material backup."""
import datetime
import os
from pathlib import Path
import shutil
import sqlite3
import sys

source = Path(sys.argv[1])
base = Path(sys.argv[2])
base.mkdir(mode=0o700, parents=True, exist_ok=True)
if base.stat().st_mode & 0o077:
    raise SystemExit('backup directory is not private')
stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
stage = base / ('.partial-' + stamp)
stage.mkdir(mode=0o700)
db = stage / 'storage.sqlite'
try:
    src = sqlite3.connect((source / 'storage.sqlite').as_uri() + '?mode=ro', uri=True, timeout=30)
    dst = sqlite3.connect(db)
    try:
        src.execute('BEGIN')
        src.execute('SELECT count(*) FROM sqlite_master').fetchone()
        src.backup(dst, pages=256, sleep=0.05)
        if dst.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise RuntimeError('backup integrity check failed')
        for table in ('provider_connections', 'api_keys', '_omniroute_migrations'):
            if not dst.execute('SELECT 1 FROM sqlite_master WHERE type=? AND name=?', ('table', table)).fetchone():
                raise RuntimeError('backup required table absent: ' + table)
    finally:
        dst.close()
        src.close()
    os.chmod(db, 0o600)
    env = stage / '.env'
    with (source / '.env').open('rb') as inf, env.open('xb') as outf:
        os.chmod(env, 0o600)
        shutil.copyfileobj(inf, outf)
        outf.flush()
        os.fsync(outf.fileno())
    with db.open('rb') as f:
        os.fsync(f.fileno())
    directory = os.open(stage, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    final = base / stamp
    os.rename(stage, final)
    parent = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    print('omniroute_backup=pass path=' + str(final))
except Exception as exc:
    print('omniroute_backup=failed type=' + type(exc).__name__, file=sys.stderr)
    raise SystemExit(1)
