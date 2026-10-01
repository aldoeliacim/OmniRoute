#!/usr/bin/env python3
"""Behavioral tests for the Chill import remux hook."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fixseek  # noqa: E402


class MediaFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="fixseek-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def make_mkv(self, name: str, *, seekable: bool) -> Path:
        target = self.tmp / name
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
        ]
        if seekable:
            subprocess.run([*command, str(target)], check=True)
        else:
            with target.open("wb") as output:
                subprocess.run(
                    [*command, "-f", "matroska", "pipe:1"],
                    check=True,
                    stdout=output,
                )
        return target

    def make_rich_bad_mkv(self, name: str, *, language: str | None = None) -> Path:
        target = self.tmp / name
        subtitle = self.tmp / "subtitle.srt"
        subtitle.write_text("1\n00:00:00,100 --> 00:00:01,000\nHola mundo\n")
        attachment = self.tmp / "cover.txt"
        attachment.write_text("cover")
        language_arguments = (
            []
            if language is None
            else [
                "-metadata:s:a:0",
                f"language={language}",
                "-metadata:s:s:0",
                f"language={language}",
            ]
        )
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-f",
            "srt",
            "-i",
            str(subtitle),
            "-t",
            "2",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:s",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-c:s",
            "srt",
            *language_arguments,
            "-attach",
            str(attachment),
            "-metadata:s:t",
            "mimetype=text/plain",
            "-f",
            "matroska",
            "pipe:1",
        ]
        with target.open("wb") as output:
            subprocess.run(command, check=True, stdout=output)
        return target


class DetectionTests(MediaFixture):
    def test_first_seek_head_with_cues_is_seekable(self) -> None:
        self.assertTrue(fixseek.is_seekable(self.make_mkv("good.mkv", seekable=True)))

    def test_first_seek_head_without_cues_is_not_seekable(self) -> None:
        self.assertFalse(fixseek.is_seekable(self.make_mkv("bad.mkv", seekable=False)))

    def test_invalid_matroska_is_an_error_not_a_false_bad_verdict(self) -> None:
        invalid = self.tmp / "invalid.mkv"
        invalid.write_bytes(b"not matroska")
        with self.assertRaises(fixseek.FixSeekError):
            fixseek.is_seekable(invalid)

    def test_detection_stops_after_first_seek_head_instead_of_scanning_media(self) -> None:
        source = self.tmp / "large.mkv"
        source.touch()
        slow_mkvinfo = self.tmp / "slow-mkvinfo"
        slow_mkvinfo.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import time
                print("|+ Seek head", flush=True)
                print("| + Seek entry", flush=True)
                print("|  + Seek ID: 0x15 0x49 0xa9 0x66 (KaxInfo)", flush=True)
                print("|+ Segment information", flush=True)
                time.sleep(3)
                """
            )
        )
        slow_mkvinfo.chmod(0o755)

        started = time.monotonic()
        self.assertFalse(fixseek.is_seekable(source, mkvinfo=str(slow_mkvinfo)))
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 1.0, f"classification read past SeekHead for {elapsed:.2f}s")

    def test_large_mkvinfo_stderr_cannot_deadlock_classification(self) -> None:
        source = self.tmp / "large.mkv"
        source.touch()
        noisy_mkvinfo = self.tmp / "noisy-mkvinfo"
        noisy_mkvinfo.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import sys
                sys.stderr.write("x" * 200_000)
                sys.stderr.flush()
                print("|+ Seek head", flush=True)
                print("| + Seek entry", flush=True)
                print("|  + Seek ID: 0x1c 0x53 0xbb 0x6b (KaxCues)", flush=True)
                """
            )
        )
        noisy_mkvinfo.chmod(0o755)
        command = [
            sys.executable,
            str(HERE / "fixseek.py"),
            "--check",
            "--mkvinfo",
            str(noisy_mkvinfo),
            str(source),
        ]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            stdout, stderr = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            self.fail("classification deadlocked on mkvinfo stderr")
        self.assertEqual(0, process.returncode, (stdout, stderr))

    def test_stream_hashes_preserve_same_type_track_order(self) -> None:
        # Real distinct audio tracks: an empty file plus fake ffmpeg output
        # cannot exercise inventory discovery or actual decoded-track order.
        source = self.tmp / "ordered.mkv"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
                "-t", "2", "-map", "0:a", "-map", "1:a",
                "-c:a", "pcm_s16le", str(source),
            ],
            check=True,
            timeout=20,
        )
        expected = []
        for index in (0, 1):
            result = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
                    "-i", str(source), "-map", f"0:{index}",
                    "-threads", "1", "-f", "md5", "-",
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=20,
            )
            digest = result.stdout.strip().removeprefix("MD5=")
            self.assertEqual(32, len(digest))
            expected.append(("a", digest))
        self.assertNotEqual(expected[0], expected[1])
        self.assertEqual(tuple(expected), fixseek.stream_hashes(source))

    def test_cli_self_test_exercises_a_real_pipe_generated_bad_mkv(self) -> None:
        result = subprocess.run(
            [sys.executable, str(HERE / "fixseek.py"), "--self-test"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("self-test ok", result.stdout)


class RepairTests(MediaFixture):
    def test_bad_file_is_repaired_without_changing_streams_or_metadata(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        before_hashes = fixseek.stream_hashes(broken)
        os.chmod(broken, 0o640)
        fixed_time_ns = 1_700_000_000_123_456_789
        os.utime(broken, ns=(fixed_time_ns, fixed_time_ns))

        self.assertEqual("repaired", fixseek.repair(broken))

        self.assertTrue(fixseek.is_seekable(broken))
        self.assertEqual(before_hashes, fixseek.stream_hashes(broken))
        after = broken.stat()
        self.assertEqual(0o640, stat.S_IMODE(after.st_mode))
        self.assertEqual(fixed_time_ns, after.st_mtime_ns)
        self.assertEqual([], list(self.tmp.glob(".*.fixseek-*.mkv")))

    def test_semantic_chapter_hash_ignores_only_mkvmerge_auto_fields(self) -> None:
        source = self.tmp / "source-chapters.xml"
        remuxed = self.tmp / "remuxed-chapters.xml"
        changed = self.tmp / "changed-chapters.xml"
        source.write_text(
            """<?xml version="1.0"?>
            <Chapters><EditionEntry><EditionFlagDefault>1</EditionFlagDefault>
            <ChapterAtom><ChapterUID>111</ChapterUID>
            <ChapterTimeStart>00:00:00.000000000</ChapterTimeStart>
            <ChapterTimeEnd>00:00:10.000000000</ChapterTimeEnd>
            <ChapterDisplay><ChapterString>Opening</ChapterString>
            <ChapterLanguage>eng</ChapterLanguage></ChapterDisplay>
            </ChapterAtom></EditionEntry></Chapters>"""
        )
        remuxed.write_text(
            """<?xml version="1.0"?>
            <Chapters>
              <EditionEntry><EditionFlagDefault>1</EditionFlagDefault>
                <EditionUID>999</EditionUID>
                <ChapterAtom><ChapterUID>222</ChapterUID>
                  <ChapterTimeStart>00:00:00.000000000</ChapterTimeStart>
                  <ChapterTimeEnd>00:00:10.000000000</ChapterTimeEnd>
                  <ChapterDisplay><ChapterString>Opening</ChapterString>
                    <ChapterLanguage>eng</ChapterLanguage>
                    <ChapLanguageIETF>en</ChapLanguageIETF>
                  </ChapterDisplay>
                </ChapterAtom>
              </EditionEntry>
            </Chapters>"""
        )
        changed.write_text(remuxed.read_text().replace("Opening", "Changed"))

        source_hash = fixseek._semantic_chapters_sha256(source)
        self.assertEqual(source_hash, fixseek._semantic_chapters_sha256(remuxed))
        self.assertNotEqual(source_hash, fixseek._semantic_chapters_sha256(changed))

    def test_subtitles_attachments_and_av_streams_survive_repair(self) -> None:
        broken = self.make_rich_bad_mkv("rich-bad.mkv")
        before_av = fixseek.stream_hashes(broken)
        before_supplemental = fixseek.supplemental_manifest(broken)
        self.assertIsNotNone(before_supplemental["segment_uid"])

        self.assertEqual("repaired", fixseek.repair(broken))

        self.assertEqual(before_av, fixseek.stream_hashes(broken))
        self.assertEqual(before_supplemental, fixseek.supplemental_manifest(broken))
        self.assertEqual({"v", "a"}, {stream_type for stream_type, _digest in before_av})

    def test_remux_that_drops_subtitles_is_rejected_before_replace(self) -> None:
        broken = self.make_rich_bad_mkv("rich-bad.mkv")
        before = broken.read_bytes()
        marker = self.tmp / "mkvmerge-was-called"
        dropping_mkvmerge = self.tmp / "dropping-mkvmerge"
        dropping_mkvmerge.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import os
                from pathlib import Path
                import sys

                Path({str(marker)!r}).touch()
                arguments = sys.argv[1:]
                arguments.insert(-1, "-S")
                os.execvp("mkvmerge", ["mkvmerge", *arguments])
                """
            )
        )
        dropping_mkvmerge.chmod(0o755)

        with self.assertRaises(fixseek.FixSeekError):
            fixseek.repair(broken, mkvmerge=str(dropping_mkvmerge))

        self.assertTrue(marker.exists(), "repair failed before exercising post-remux verification")
        self.assertEqual(before, broken.read_bytes())

    def test_remux_output_uses_a_private_same_filesystem_directory(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        marker = self.tmp / "temporary-layout.json"
        inspecting_mkvmerge = self.tmp / "inspecting-mkvmerge"
        inspecting_mkvmerge.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import json
                import os
                from pathlib import Path
                import stat
                import sys

                output = Path(sys.argv[sys.argv.index("-o") + 1])
                source = Path(sys.argv[-1])
                Path({str(marker)!r}).write_text(json.dumps({{
                    "same_parent": output.parent == source.parent,
                    "mode": stat.S_IMODE(output.parent.stat().st_mode),
                    "same_device": output.parent.stat().st_dev == source.stat().st_dev,
                }}))
                os.execvp("mkvmerge", ["mkvmerge", *sys.argv[1:]])
                """
            )
        )
        inspecting_mkvmerge.chmod(0o755)

        self.assertEqual("repaired", fixseek.repair(broken, mkvmerge=str(inspecting_mkvmerge)))

        layout = json.loads(marker.read_text())
        self.assertFalse(layout["same_parent"])
        self.assertEqual(0o700, layout["mode"])
        self.assertTrue(layout["same_device"])

    def test_noncooperating_replacement_is_never_overwritten(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        newer_bytes = b"a newer import that must win"
        racing_mkvmerge = self.tmp / "racing-mkvmerge"
        racing_mkvmerge.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import os
                from pathlib import Path
                import subprocess
                import sys
                import tempfile

                source = Path(sys.argv[-1])
                subprocess.run(["mkvmerge", *sys.argv[1:]], check=True)
                descriptor, replacement = tempfile.mkstemp(dir=source.parent)
                os.write(descriptor, {newer_bytes!r})
                os.close(descriptor)
                os.replace(replacement, source)
                """
            )
        )
        racing_mkvmerge.chmod(0o755)

        with self.assertRaises(fixseek.FixSeekError):
            fixseek.repair(broken, mkvmerge=str(racing_mkvmerge))

        self.assertEqual(newer_bytes, broken.read_bytes())

    def test_writer_after_exchange_wins_without_false_success(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        outsider_bytes = b"a writer that arrived after the exchange"
        real_exchange = fixseek._rename_exchange
        exchange_calls = 0

        def exchange_then_race(first: Path, second: Path) -> None:
            nonlocal exchange_calls
            exchange_calls += 1
            real_exchange(first, second)
            if exchange_calls == 1:
                descriptor, outsider = tempfile.mkstemp(dir=broken.parent)
                os.write(descriptor, outsider_bytes)
                os.close(descriptor)
                os.replace(outsider, broken)

        with mock.patch.object(fixseek, "_rename_exchange", side_effect=exchange_then_race):
            with self.assertRaises(fixseek.FixSeekError):
                fixseek.repair(broken)

        self.assertEqual(outsider_bytes, broken.read_bytes())

    def test_same_inode_writer_after_precheck_is_not_deleted(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        real_exchange = fixseek._rename_exchange
        mutated_bytes: bytes | None = None
        exchange_calls = 0

        def mutate_then_exchange(first: Path, second: Path) -> None:
            nonlocal exchange_calls, mutated_bytes
            exchange_calls += 1
            if exchange_calls == 1:
                before = second.stat()
                payload = bytearray(second.read_bytes())
                payload[-1] ^= 1
                mutated_bytes = bytes(payload)
                second.write_bytes(mutated_bytes)
                os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns))
            real_exchange(first, second)

        with mock.patch.object(fixseek, "_rename_exchange", side_effect=mutate_then_exchange):
            with self.assertRaises(fixseek.FixSeekError):
                fixseek.repair(broken)

        self.assertIsNotNone(mutated_bytes)
        self.assertEqual(mutated_bytes, broken.read_bytes())

    def test_two_in_place_writers_during_exchange_are_both_preserved(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        real_exchange = fixseek._rename_exchange
        writer_a: bytes | None = None
        writer_b: bytes | None = None
        exchange_calls = 0

        def two_writer_exchange(first: Path, second: Path) -> None:
            nonlocal exchange_calls, writer_a, writer_b
            exchange_calls += 1
            if exchange_calls == 1:
                source_stat = second.stat()
                payload_a = bytearray(second.read_bytes())
                payload_a[-1] ^= 1
                writer_a = bytes(payload_a)
                second.write_bytes(writer_a)
                os.utime(second, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
                real_exchange(first, second)

                output_stat = second.stat()
                payload_b = bytearray(second.read_bytes())
                payload_b[-2] ^= 1
                writer_b = bytes(payload_b)
                second.write_bytes(writer_b)
                os.utime(second, ns=(output_stat.st_atime_ns, output_stat.st_mtime_ns))
            else:
                real_exchange(first, second)

        with mock.patch.object(fixseek, "_rename_exchange", side_effect=two_writer_exchange):
            with self.assertRaises(fixseek.FixSeekRacePreserved):
                fixseek.repair(broken)

        self.assertEqual(writer_b, broken.read_bytes())
        recovery_files = list(broken.parent.glob(f".{broken.name}.fixseek-*/output.mkv"))
        self.assertEqual(1, len(recovery_files))
        self.assertEqual(writer_a, recovery_files[0].read_bytes())

    def test_post_exchange_hash_error_preserves_displaced_source(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        original_bytes = broken.read_bytes()
        real_stable_hash = fixseek._stable_sha256
        output_hash_calls = 0

        def fail_while_classifying_displaced(path: Path):
            nonlocal output_hash_calls
            if path.name == "output.mkv":
                output_hash_calls += 1
                if output_hash_calls == 2:
                    raise OSError("injected post-exchange read failure")
            return real_stable_hash(path)

        with mock.patch.object(
            fixseek, "_stable_sha256", side_effect=fail_while_classifying_displaced
        ):
            with self.assertRaises(fixseek.FixSeekRacePreserved):
                fixseek.repair(broken)

        recovery_files = list(broken.parent.glob(f".{broken.name}.fixseek-*/output.mkv"))
        self.assertEqual(1, len(recovery_files))
        self.assertEqual(original_bytes, recovery_files[0].read_bytes())

    def test_stable_hash_is_descriptor_bound_and_never_reopens_path(self) -> None:
        source = self.tmp / "source.bin"
        source.write_bytes(b"descriptor-bound")
        with mock.patch.object(Path, "open", side_effect=AssertionError("path reopened")):
            digest, _identity, stable = fixseek._stable_sha256(source)
        self.assertTrue(stable)
        self.assertEqual(hashlib.sha256(b"descriptor-bound").hexdigest(), digest)

    def test_xattr_enumeration_failure_keeps_original(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        before = broken.read_bytes()
        with mock.patch.object(fixseek.os, "listxattr", side_effect=OSError("denied")):
            with self.assertRaises(fixseek.FixSeekError):
                fixseek.repair(broken)
        self.assertEqual(before, broken.read_bytes())

    def test_good_file_is_not_replaced(self) -> None:
        good = self.make_mkv("good.mkv", seekable=True)
        before = good.stat()

        self.assertEqual("already-seekable", fixseek.repair(good))

        after = good.stat()
        self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)

    def test_failed_remux_keeps_original_byte_for_byte(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        before = broken.read_bytes()
        failing_mkvmerge = self.tmp / "mkvmerge-fails"
        failing_mkvmerge.write_text("#!/bin/sh\nexit 42\n")
        failing_mkvmerge.chmod(0o755)

        with self.assertRaises(fixseek.FixSeekError):
            fixseek.repair(broken, mkvmerge=str(failing_mkvmerge))

        self.assertEqual(before, broken.read_bytes())
        self.assertEqual([], list(self.tmp.glob(".*.fixseek-*.mkv")))

    def test_two_concurrent_hooks_remux_the_file_only_once(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        counter = self.tmp / "mkvmerge-count"
        serialized_mkvmerge = self.tmp / "counting-mkvmerge"
        serialized_mkvmerge.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import fcntl
                import os
                from pathlib import Path
                import time

                counter = Path({str(counter)!r})
                with counter.open("a+") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX)
                    handle.seek(0)
                    count = int(handle.read() or "0") + 1
                    handle.seek(0)
                    handle.truncate()
                    handle.write(str(count))
                    handle.flush()
                    fcntl.flock(handle, fcntl.LOCK_UN)
                time.sleep(0.5)
                os.execvp("mkvmerge", ["mkvmerge", *os.sys.argv[1:]])
                """
            )
        )
        serialized_mkvmerge.chmod(0o755)
        command = [
            sys.executable,
            str(HERE / "fixseek.py"),
            "--apply",
            "--mkvmerge",
            str(serialized_mkvmerge),
            str(broken),
        ]

        first = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        second = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        first_stdout, first_stderr = first.communicate(timeout=20)
        second_stdout, second_stderr = second.communicate(timeout=20)

        self.assertEqual(0, first.returncode, first_stderr)
        self.assertEqual(0, second.returncode, second_stderr)
        self.assertEqual("1", counter.read_text())
        self.assertEqual(
            {"repaired", "already-seekable"},
            {first_stdout.strip().split()[0], second_stdout.strip().split()[0]},
        )
        self.assertTrue(fixseek.is_seekable(broken))


class HookTests(MediaFixture):
    def run_hook(self, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        fixseek_runner = self.tmp / "fixseek-runner"
        fixseek_runner.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import os
                import sys
                os.execv(
                    sys.executable,
                    [sys.executable, {str(HERE / 'fixseek.py')!r}, *sys.argv[1:]],
                )
                """
            )
        )
        fixseek_runner.chmod(0o755)
        merged_env = os.environ.copy()
        merged_env.update(env)
        merged_env.setdefault("CHILL_FIXSEEK", str(fixseek_runner))
        return subprocess.run(
            ["bash", str(HERE / "chill-import-remux.sh")],
            env=merged_env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_hook_has_portable_bash_shebang(self) -> None:
        first_line = (HERE / "chill-import-remux.sh").read_text().splitlines()[0]
        self.assertEqual("#!/usr/bin/env bash", first_line)

    def test_test_event_exercises_fixseek_self_test(self) -> None:
        marker = self.tmp / "self-test-called"
        verifier = self.tmp / "self-test-verifier"
        verifier.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                from pathlib import Path
                import sys
                if sys.argv[1:] != ["--self-test"]:
                    raise SystemExit(64)
                Path({str(marker)!r}).touch()
                print("self-test ok")
                """
            )
        )
        verifier.chmod(0o755)
        result = self.run_hook(
            {"radarr_eventtype": "Test", "CHILL_FIXSEEK": str(verifier)}
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(marker.exists())
        self.assertIn("self-test ok", result.stdout)

    def test_non_mkv_is_a_successful_noop(self) -> None:
        other = self.tmp / "movie.mp4"
        other.touch()
        result = self.run_hook(
            {"radarr_eventtype": "Download", "radarr_moviefile_path": str(other)}
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_hook_repairs_a_real_bad_import(self) -> None:
        broken = self.make_mkv("bad.mkv", seekable=False)
        result = self.run_hook(
            {"sonarr_eventtype": "Download", "sonarr_episodefile_path": str(broken)}
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(fixseek.is_seekable(broken))

    def test_hook_fails_closed_when_remux_cannot_be_verified(self) -> None:
        invalid = self.tmp / "invalid.mkv"
        invalid.write_bytes(b"not matroska")
        result = self.run_hook(
            {"radarr_eventtype": "Download", "radarr_moviefile_path": str(invalid)}
        )
        self.assertNotEqual(0, result.returncode)


class ManifestCanonicalizationTests(MediaFixture):
    """A stream copy restates container metadata; only real changes may fail."""

    def identification(self, tracks: list[dict], *, attachments: list[dict] | None = None) -> dict:
        return {
            "container": {
                "recognized": True,
                "supported": True,
                "properties": {
                    "is_providing_timestamps": True,
                    "segment_uid": "00112233445566778899aabbccddeeff",
                },
            },
            "tracks": tracks,
            "attachments": [] if attachments is None else attachments,
            "errors": [],
        }

    def audio_track(self, **properties: object) -> dict:
        return {
            "id": 0,
            "type": "audio",
            "codec": "AAC",
            "properties": {"codec_id": "A_AAC", **properties},
        }

    def subtitle_track(self, **properties: object) -> dict:
        return {
            "id": 1,
            "type": "subtitles",
            "codec": "HDMV PGS",
            "properties": {"codec_id": "S_HDMV/PGS", "track_name": "English", **properties},
        }

    def write_mkvmerge_stub(self, name: str, payload: dict) -> str:
        """Fake only the ``-J`` identification; the language table stays real."""

        stub = self.tmp / name
        stub.write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import json
                import os
                import sys

                if "--list-languages" in sys.argv[1:]:
                    os.execvp("mkvmerge", ["mkvmerge", *sys.argv[1:]])
                print(json.dumps({payload!r}))
                """
            )
        )
        stub.chmod(0o755)
        return str(stub)

    def real_substrate(self) -> Path:
        """A real Matroska file the manifest can extract from, reused verbatim."""

        if not hasattr(self, "_substrate"):
            self._substrate = self.make_rich_bad_mkv("substrate.mkv")
        return self._substrate

    def test_repair_accepts_a_real_remux_that_only_restates_the_language(self) -> None:
        broken = self.make_rich_bad_mkv("rich-bad.mkv", language="eng")
        self.assertFalse(fixseek.is_seekable(broken))

        self.assertEqual("repaired", fixseek.repair(broken))

        self.assertTrue(fixseek.is_seekable(broken))

    def test_remux_restating_an_equivalent_language_keeps_the_manifest_equal(self) -> None:
        source = self.make_rich_bad_mkv("rich-bad.mkv", language="eng")
        before = fixseek.supplemental_manifest(source)
        remuxed = self.tmp / "remuxed.mkv"
        subprocess.run(
            [
                "mkvmerge",
                "-q",
                "--segment-uid",
                before["segment_uid"],
                "-o",
                str(remuxed),
                str(source),
            ],
            check=True,
        )

        self.assertEqual(before, fixseek.supplemental_manifest(remuxed))

    def test_muxer_derived_container_properties_are_not_a_mismatch(self) -> None:
        before = self.write_mkvmerge_stub(
            "before-mkvmerge",
            self.identification([self.audio_track(language="eng", default_track=True)]),
        )
        after = self.write_mkvmerge_stub(
            "after-mkvmerge",
            self.identification(
                [
                    self.audio_track(
                        language="eng",
                        language_ietf="en",
                        default_track=True,
                        default_duration=21333333,
                    )
                ]
            ),
        )

        source = self.real_substrate()
        self.assertEqual(
            fixseek.supplemental_manifest(source, mkvmerge=before, mkvextract="mkvextract"),
            fixseek.supplemental_manifest(source, mkvmerge=after, mkvextract="mkvextract"),
        )

    def test_content_encoding_report_is_not_a_mismatch(self) -> None:
        before = self.write_mkvmerge_stub(
            "before-mkvmerge", self.identification([self.subtitle_track(language="eng")])
        )
        after = self.write_mkvmerge_stub(
            "after-mkvmerge",
            self.identification(
                [
                    self.subtitle_track(
                        language="eng",
                        language_ietf="en",
                        content_encoding_algorithms="0",
                    )
                ]
            ),
        )

        source = self.real_substrate()
        self.assertEqual(
            fixseek.supplemental_manifest(source, mkvmerge=before, mkvextract="mkvextract"),
            fixseek.supplemental_manifest(source, mkvmerge=after, mkvextract="mkvextract"),
        )

    def test_a_different_language_is_still_a_mismatch(self) -> None:
        before = self.write_mkvmerge_stub(
            "before-mkvmerge",
            self.identification([self.audio_track(language="eng", language_ietf="en")]),
        )
        after = self.write_mkvmerge_stub(
            "after-mkvmerge",
            self.identification([self.audio_track(language="fre", language_ietf="fr")]),
        )

        source = self.real_substrate()
        self.assertNotEqual(
            fixseek.supplemental_manifest(source, mkvmerge=before, mkvextract="mkvextract"),
            fixseek.supplemental_manifest(source, mkvmerge=after, mkvextract="mkvextract"),
        )

    def test_losing_a_region_subtag_is_still_a_mismatch(self) -> None:
        before = self.write_mkvmerge_stub(
            "before-mkvmerge",
            self.identification([self.audio_track(language="spa", language_ietf="es-MX")]),
        )
        after = self.write_mkvmerge_stub(
            "after-mkvmerge",
            self.identification([self.audio_track(language="spa", language_ietf="es")]),
        )

        source = self.real_substrate()
        self.assertNotEqual(
            fixseek.supplemental_manifest(source, mkvmerge=before, mkvextract="mkvextract"),
            fixseek.supplemental_manifest(source, mkvmerge=after, mkvextract="mkvextract"),
        )

    def test_changed_disposition_is_still_a_mismatch(self) -> None:
        before = self.write_mkvmerge_stub(
            "before-mkvmerge",
            self.identification([self.subtitle_track(default_track=False, forced_track=False)]),
        )
        after = self.write_mkvmerge_stub(
            "after-mkvmerge",
            self.identification([self.subtitle_track(default_track=True, forced_track=False)]),
        )

        source = self.real_substrate()
        self.assertNotEqual(
            fixseek.supplemental_manifest(source, mkvmerge=before, mkvextract="mkvextract"),
            fixseek.supplemental_manifest(source, mkvmerge=after, mkvextract="mkvextract"),
        )

    def test_canonical_language_tag_maps_both_iso639_spellings(self) -> None:
        canonical = lambda value, legacy: fixseek._canonical_language_tag(  # noqa: E731
            value, legacy=legacy, mkvmerge="mkvmerge"
        )
        self.assertEqual("eng", canonical("en", None))
        self.assertEqual("eng", canonical("eng", None))
        self.assertEqual("eng", canonical(None, "en"))
        self.assertEqual("spa-MX", canonical("es-MX", "spa"))
        self.assertEqual("und", canonical(None, "und"))
        self.assertIsNone(canonical(None, None))


if __name__ == "__main__":
    unittest.main()
