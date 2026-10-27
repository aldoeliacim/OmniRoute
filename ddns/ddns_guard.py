"""Enforce the direct-origin DNS postcondition after native ddclient runs."""
import argparse
import ipaddress
import json
import pathlib
import sys
import urllib.error
import urllib.request

ZONE = '4d228e8c7cd2ae8e296bcfe00a36f12e'
RECORD = '78e7cae6fd54242ff2552f5ca3b281d6'
NAME = 'chill.watch'


def reconcile(api, wan, record_id):
    address = ipaddress.ip_address(wan)
    if address.version != 4 or not address.is_global:
        raise ValueError('WAN discovery did not return a global IPv4')

    def checked_record():
        record = api('GET')
        if not isinstance(record, dict) or any(
            record.get(key) != expected for key, expected in
            [('id', record_id), ('name', NAME), ('type', 'A')]
        ):
            raise RuntimeError('Cloudflare returned an unexpected DNS record')
        return record

    expected = {'content': str(address), 'proxied': False, 'ttl': 300}
    current = checked_record()
    if any(current.get(key) != value for key, value in expected.items()):
        api('PATCH', expected)
        current = checked_record()
    if any(current.get(key) != value for key, value in expected.items()):
        raise RuntimeError('DNS readback does not match direct-origin policy')


def request_json(url, token, method, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={'Authorization': 'Bearer ' + token,
                 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        # Do not include provider response bodies or credential-bearing requests.
        raise RuntimeError(f'Cloudflare HTTP {exc.code}') from None
    if not isinstance(result, dict) or result.get('success') is not True:
        raise RuntimeError('Cloudflare API did not confirm success')
    return result.get('result')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--token-file', required=True)
    args = parser.parse_args()
    token = pathlib.Path(args.token_file).read_text().strip()
    if not token or any(c.isspace() for c in token):
        raise ValueError('Invalid token file format')
    with urllib.request.urlopen('https://checkip.amazonaws.com/', timeout=15) as response:
        wan = response.read(128).decode().strip()
    url = f'https://api.cloudflare.com/client/v4/zones/{ZONE}/dns_records/{RECORD}'
    reconcile(lambda method, body=None: request_json(url, token, method, body), wan, RECORD)
    print('Verified chill.watch: current WAN IPv4, DNS-only, TTL 300')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'DDNS postcondition FAILED: {exc}', file=sys.stderr)
        sys.exit(1)
