#!/usr/bin/env python3
"""Replay the 2026-09-13 attached-picture streamhash OOM, with bounded real ffmpeg."""
from __future__ import annotations

import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixseek


def bounded_run(command):
    """Exercise real commands; kill only our child if it exceeds the test budget."""
    def limits():
        resource.setrlimit(resource.RLIMIT_AS, (16 * 1024**3, 16 * 1024**3))
        resource.setrlimit(resource.RLIMIT_CPU, (45, 45))

    peak = 0
    with tempfile.TemporaryFile(mode="w+") as out, tempfile.TemporaryFile(mode="w+") as err:
        child = subprocess.Popen(command, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                                 preexec_fn=limits)
        start = time.monotonic()
        try:
            while child.poll() is None:
                try:
                    status = Path(f"/proc/{child.pid}/status").read_text()
                    rss = next((int(line.split()[1]) for line in status.splitlines()
                                if line.startswith("VmRSS:")), 0)
                    peak = max(peak, rss)
                except FileNotFoundError:
                    pass
                if peak > 384 * 1024:
                    raise AssertionError(f"stream_hashes exceeded 384 MiB: peak_rss_kib={peak}")
                if time.monotonic() - start > 60:
                    raise AssertionError("stream_hashes did not finish the full synthetic stream in 60s")
                time.sleep(0.005)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
            print(f"real subprocess peak_rss_kib={peak} rc={child.returncode} argv={command}", flush=True)
        out.seek(0)
        err.seek(0)
        result = subprocess.CompletedProcess(command, child.returncode, out.read(), err.read())
        if result.returncode:
            raise fixseek.FixSeekError(f"real subprocess failed: {result.stderr}")
        return result


class HashMemoryTests(unittest.TestCase):
    def test_replay_20260913_attached_picture_full_hashes_below_memory_budget(self):
        with tempfile.TemporaryDirectory(prefix="fixseek-hash-memory-") as directory:
            directory = Path(directory)
            cover = directory / "cover.jpg"
            media = directory / "hd.mkv"
            base = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
            subprocess.run(base + ["-f", "lavfi", "-i", "color=red:size=128x128",
                                  "-frames:v", "1", "-threads:v", "1", str(cover)], check=True, timeout=20)
            subprocess.run(base + ["-f", "lavfi", "-i", "color=blue:size=1280x720:rate=25",
                                  "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                                  "-t", "30", "-c:v", "mpeg4", "-threads:v", "1", "-c:a", "aac",
                                  "-attach", str(cover), "-metadata:s:t", "mimetype=image/jpeg",
                                  str(media)], check=True, timeout=45)
            # Independent full-stream raw output MD5 oracle; neither -t nor frame limits.
            expected = []
            for index, kind in ((0, "v"), (2, "v"), (1, "a")):
                result = bounded_run(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(media),
                                      "-map", f"0:{index}", "-threads", "1", "-f", "md5", "-"])
                digest = result.stdout.strip().removeprefix("MD5=")
                self.assertEqual(32, len(digest))
                self.assertNotEqual("d41d8cd98f00b204e9800998ecf8427e", digest)
                expected.append((kind, digest))
            with mock.patch.object(fixseek, "_run", side_effect=bounded_run):
                actual = fixseek.stream_hashes(media)
            self.assertEqual(tuple(expected), actual)
            print(f"FULL STREAM HASHES including JPEG: {actual}", flush=True)


class HashValidationTests(unittest.TestCase):
    streams = [{"index": 3, "codec_type": "audio"},
               {"index": 7, "codec_type": "video"},
               {"index": 9, "codec_type": "audio"},
               {"index": 11, "codec_type": "video"},
               {"index": 12, "codec_type": "subtitle"}]

    def call(self, streams, outputs):
        results = [subprocess.CompletedProcess([], 0, json.dumps({"streams": streams}), "")]
        results += [subprocess.CompletedProcess([], 0, output, "") for output in outputs]
        with mock.patch.object(fixseek, "_run", side_effect=results):
            return fixseek.stream_hashes("unused.mkv")

    def test_videos_first_and_within_type_order(self):
        self.assertEqual((("v", "1" * 32), ("v", "2" * 32), ("a", "3" * 32), ("a", "4" * 32)),
                         self.call(self.streams, [f"0,{kind},MD5={digit * 32}\n"
                                                  for kind, digit in (("v", "1"), ("v", "2"), ("a", "3"), ("a", "4"))]))

    def test_missing_extra_wrong_type_or_malformed_hash_fails_closed(self):
        valid = "0,v,MD5=" + "1" * 32 + "\n"
        for output in ("", valid + valid, valid.replace(",v,", ",a,"), valid + "garbage\n",
                       valid.replace("MD5=", "SHA256="), valid.replace("0,v,", "1,v,")):
            with self.subTest(output=output), self.assertRaises(fixseek.FixSeekError):
                self.call([{"index": 0, "codec_type": "video"}], [output])

    def test_no_av_or_malformed_stream_inventory_fails_closed(self):
        for streams in ([], [{"index": 0, "codec_type": "subtitle"}],
                        [{"codec_type": "video"}], [{"index": "0", "codec_type": "video"}],
                        [{"index": -1, "codec_type": "video"}],
                        [{"index": 0, "codec_type": "video"}] * 2, None):
            with self.subTest(streams=streams), self.assertRaises(fixseek.FixSeekError):
                self.call(streams, [])

    def test_probe_json_failure_fails_closed(self):
        with mock.patch.object(fixseek, "_run", return_value=subprocess.CompletedProcess([], 0, "bad JSON", "")):
            with self.assertRaises(fixseek.FixSeekError):
                fixseek.stream_hashes("unused.mkv")

    def test_subprocess_failure_fails_closed(self):
        inventory = subprocess.CompletedProcess([], 0, json.dumps({"streams": [{"index": 0, "codec_type": "video"}]}), "")
        for results in ([fixseek.FixSeekError("probe failed")], [inventory, fixseek.FixSeekError("decode failed")]):
            with mock.patch.object(fixseek, "_run", side_effect=results):
                with self.assertRaises(fixseek.FixSeekError):
                    fixseek.stream_hashes("unused.mkv")


if __name__ == "__main__":
    unittest.main()
