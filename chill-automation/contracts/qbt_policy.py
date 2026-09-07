"""Merge owned qBittorrent policy without replacing credentials or Qt values.

NixOS serverConfig replaces the entire INI; that interface is intentionally not
used for an existing mutable profile. Invoke only before the daemon starts.
"""
from pathlib import Path
import os
import re
import sys
import tempfile

POLICY = {
    'Preferences': {
        'WebUI\\AuthSubnetWhitelistEnabled': 'false',
        'WebUI\\AuthSubnetWhitelist': '127.0.0.1/32',
        'WebUI\\LocalHostAuth': 'false',
        'WebUI\\HostHeaderValidation': 'true',
        'WebUI\\ServerDomains': 'localhost;127.0.0.1;::1;100.64.1.1;huitecoya',
    },
    'BitTorrent': {
        'Session\\TempPath': '/downloads/qbt/incomplete',
        'Session\\TempPathEnabled': 'true',
    },
}


def enforce(text):
    for section, fields in POLICY.items():
        pattern = re.compile(r'(?ms)^\[' + re.escape(section) + r'\]\n(.*?)(?=^\[|\Z)')
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise ValueError('Missing or duplicated qBittorrent section: ' + section)
        match = matches[0]
        body = match.group(1)
        for key, value in fields.items():
            row = re.compile(r'(?m)^' + re.escape(key) + r'=.*(?:\n|\Z)')
            found = list(row.finditer(body))
            if len(found) > 1:
                raise ValueError('Duplicated owned qBittorrent setting')
            replacement = key + '=' + value + '\n'
            if found:
                body = row.sub(lambda _: replacement, body)
            else:
                body = body + ('' if not body or body.endswith('\n') else '\n') + replacement
        text = text[:match.start(1)] + body + text[match.end(1):]
    return text


def main(path):
    if path.is_symlink():
        raise ValueError('Symlink profile refused')
    stat = path.stat()
    before = path.read_text()
    after = enforce(before)
    if after == before:
        return
    fd, temporary = tempfile.mkstemp(prefix='.policy-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), stat.st_mode & 0o777)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
