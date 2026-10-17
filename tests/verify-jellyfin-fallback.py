"""Explicit operator-only native HLS check against local Jellyfin.

Uses a preselected media item and a synthetic QA device, never a user's session.
Does not report filenames, identifiers or authentication values in its output.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import shlex
import sqlite3
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--selected', required=True, type=Path)
parser.add_argument('--output', required=True, type=Path)
parser.add_argument('--encoder', choices=('libx264', 'h264_qsv'))
parser.add_argument('--expect-unavailable', action='store_true')
args = parser.parse_args()
assert args.encoder or args.expect_unavailable
args.output.mkdir(parents=True, exist_ok=True)
selected = json.loads(args.selected.read_text())
with closing(sqlite3.connect('file:/var/lib/jellyfin/data/jellyfin.db?mode=ro', uri=True)) as database:
    token = database.execute('select AccessToken from ApiKeys limit 1').fetchone()[0]
base = 'http://127.0.0.1:8096'
device = 'hal-fault-containment-qa-' + uuid.uuid4().hex
session = uuid.uuid4().hex
headers = {'X-Emby-Token': token,
           'X-Emby-Authorization': 'MediaBrowser Client="Fault containment QA", Device="Synthetic QA", DeviceId="' + device + '", Version="1.0"'}


def get(url):
    request = urllib.request.Request(urllib.parse.urljoin(base, url), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read(16777217)
            assert len(body) <= 16777216, 'segment exceeded bound'
            return body
    except urllib.error.HTTPError as error:
        # The exception's URL may contain a server-added token; never print it.
        status = error.code
        error.close()
        raise RuntimeError(f'HTTP {status} from native HLS') from None


params = {'MediaSourceId': selected['source'], 'VideoCodec': 'h264', 'AudioCodec': 'aac',
          'VideoBitRate': 6000000, 'AudioBitRate': 192000, 'MaxWidth': 1920,
          'MaxHeight': 1080, 'TranscodingMaxAudioChannels': 2, 'SegmentContainer': 'ts',
          'MinSegments': 1, 'BreakOnNonKeyFrames': 'true', 'DeviceId': device,
          'PlaySessionId': session}
url = '/Videos/' + selected['item'] + '/master.m3u8?' + urllib.parse.urlencode(params)
started = time.time()
completed = []
failed = None
try:
    text = get(url).decode()
    assert '#EXTM3U' in text
    links = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith('#')]
    url = urllib.parse.urljoin(base + url, links[0])
    text = get(url).decode()
    assert '#EXTM3U' in text
    links = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith('#')]
    assert len(links) >= 8
    for number, link in enumerate(links[5:8]):
        body = get(urllib.parse.urljoin(url, link))
        assert len(body) > 1024
        target = args.output / f'segment-{number}.ts'
        target.write_bytes(body)
        result = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(target), '-f', 'null', '-'],
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0 and not result.stderr, 'segment failed complete decode'
        completed.append(len(body))
except RuntimeError as error:
    failed = str(error).replace(token, '[REDACTED]')
    if not args.expect_unavailable:
        raise RuntimeError(failed) from None
finally:
    stop = urllib.request.Request(base + '/Videos/ActiveEncodings?' + urllib.parse.urlencode(
        {'DeviceId': device, 'PlaySessionId': session}), headers=headers, method='DELETE')
    with urllib.request.urlopen(stop, timeout=15) as response:
        assert response.status == 204, 'QA encoder cleanup not acknowledged'

logs = [path for path in Path('/var/lib/jellyfin/log').glob('FFmpeg.Transcode*')
        if path.stat().st_mtime >= started - 1]
commands = []
for path in logs:
    text = path.read_text(errors='replace')
    for line in text.splitlines():
        if ' -i ' in line and selected['path'] in line:
            commands.append(shlex.split(line))
if args.expect_unavailable:
    assert failed and 'HTTP 500' in failed, f'expected rejected GPU transcode, received {failed!r}'
    assert not completed, 'GPU-denied negative control unexpectedly produced video'
    print('PASS: native GPU transcode rejected while GPU access is denied')
else:
    assert not failed and len(completed) == 3
    assert any(args.encoder in command for command in commands), 'native encoder choice not verified'
    if args.encoder == 'libx264':
        assert any('libx264' in command and '-init_hw_device' not in command for command in commands), 'software path still initializes a GPU'
    print(json.dumps({'result': 'PASS', 'encoder': args.encoder, 'complete_decoded_segments': len(completed),
                      'segment_bytes': completed, 'seconds': round(time.time() - started, 2)}))
