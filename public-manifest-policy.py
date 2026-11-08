#!/usr/bin/env python3
"""Public-package manifest policy. The running service requires separate private keys."""
import base64
import json
import os
from pathlib import Path
import stat
import sys

PUBLIC_PREVIEW = {
    'previewModeId': '0' * 32,
    'previewModeSigningKey': '1' * 64,
    'previewModeEncryptionKey': '2' * 64,
}
PUBLIC_ACTION_KEY = base64.b64encode(bytes(32)).decode('ascii')
PREVIEW_PATH = Path('dist/.build/next/prerender-manifest.json')
ACTIONS_PATH = Path('dist/.build/next/server/server-reference-manifest.json')


def load(root: Path, relative: Path):
    root = root.resolve(strict=True)
    target = root / relative
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or not target.resolve(strict=True).is_relative_to(root):
        raise ValueError('manifest is not a contained regular file')
    data = json.loads(target.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('manifest must be an object')
    return target, info, data


def validate(root: Path):
    _, _, preview = load(root, PREVIEW_PATH)
    _, _, actions = load(root, ACTIONS_PATH)
    if preview.get('preview') != PUBLIC_PREVIEW or actions.get('encryptionKey') != PUBLIC_ACTION_KEY:
        raise ValueError('release contains non-placeholder manifest material')


def atomic_json(target: Path, info, data):
    tmp = target.with_name(target.name + '.public-placeholder.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, stat.S_IMODE(info.st_mode))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
    except BaseException:
        # Preserve an incomplete temporary file as evidence; do not delete it.
        raise


def sanitize(root: Path):
    pt, pi, preview = load(root, PREVIEW_PATH)
    at, ai, actions = load(root, ACTIONS_PATH)
    if not isinstance(preview.get('preview'), dict) or set(preview['preview']) != set(PUBLIC_PREVIEW):
        raise ValueError('unexpected preview manifest shape')
    if not isinstance(actions.get('encryptionKey'), str) or not actions['encryptionKey']:
        raise ValueError('unexpected action manifest shape')
    preview['preview'] = dict(PUBLIC_PREVIEW)
    actions['encryptionKey'] = PUBLIC_ACTION_KEY
    atomic_json(pt, pi, preview)
    atomic_json(at, ai, actions)
    validate(root)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in ('validate', 'sanitize'):
            raise ValueError('expected validate|sanitize and release directory')
        (validate if sys.argv[1] == 'validate' else sanitize)(Path(sys.argv[2]))
        print('public_manifest_policy=pass')
    except (ValueError, OSError, json.JSONDecodeError, UnicodeError) as error:
        print('public_manifest_policy=fail: ' + str(error), file=sys.stderr)
        sys.exit(1)
