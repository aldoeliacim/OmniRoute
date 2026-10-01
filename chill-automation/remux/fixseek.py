#!/usr/bin/env python3
"""Repair Matroska files whose first SeekHead does not reference Cues.

The malformed layout is emitted when ffmpeg writes Matroska to a non-seekable
output. Android TV's ExoPlayer then treats the file as non-seekable. A stream-copy
through mkvmerge rewrites the container indexes without touching media essence.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import fcntl
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from typing import Iterator, Sequence
import xml.etree.ElementTree as ET


class FixSeekError(RuntimeError):
    """The file could not be classified or repaired safely."""


class FixSeekRacePreserved(FixSeekError):
    """A race left an unknown file preserved in the private recovery directory."""


class FixSeekResolvedRace(FixSeekError):
    """A race was resolved and only known temporary/obsolete data remains."""


_HASH_LINE = re.compile(r"^\d+,([vasd]),MD5=([0-9a-fA-F]{32})$")


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment.update({"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"})
    try:
        return subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
    except FileNotFoundError as error:
        raise FixSeekError(f"required executable is missing: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "no diagnostic output").strip()
        raise FixSeekError(f"{command[0]} failed with rc={error.returncode}: {detail}") from error


def is_seekable(path: Path | str, *, mkvinfo: str = "mkvinfo") -> bool:
    """Return whether the first top-level SeekHead references KaxCues.

    A command/parsing failure is an error, never a "broken" verdict: treating an
    unreadable file as safely repairable would turn a diagnostic failure into a
    destructive rewrite attempt.
    """

    source = Path(path)
    if not source.is_file():
        raise FixSeekError(f"not a regular file: {source}")
    environment = os.environ.copy()
    environment.update({"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"})
    command = [mkvinfo, "--ui-language", "en_US", "-a", str(source)]
    error_log = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=error_log,
            text=True,
            env=environment,
        )
    except FileNotFoundError as error:
        error_log.close()
        raise FixSeekError(f"required executable is missing: {mkvinfo}") from error

    assert process.stdout is not None
    found_seek_head = False
    verdict: bool | None = None
    try:
        for raw_line in process.stdout:
            line = raw_line.rstrip("\n")
            if not found_seek_head:
                found_seek_head = line == "|+ Seek head"
                continue
            if "(KaxCues)" in line:
                verdict = True
                break
            if line.startswith("|+"):
                verdict = False
                break

        if verdict is not None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            return verdict

        return_code = process.wait()
        error_log.seek(0)
        detail = error_log.read().strip()
        if return_code != 0:
            raise FixSeekError(
                f"{mkvinfo} failed with rc={return_code}: {detail or 'no diagnostic output'}"
            )
        if not found_seek_head:
            raise FixSeekError(f"mkvinfo found no top-level SeekHead: {source}")
        raise FixSeekError(f"mkvinfo returned an unterminated first SeekHead: {source}")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        error_log.close()


def stream_hashes(
    path: Path | str, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe"
) -> tuple[tuple[str, str], ...]:
    """Hash complete decoded A/V streams, videos first (including cover art)."""

    source = Path(path)
    probe = _run(
        [ffprobe, "-v", "error", "-show_entries", "stream=index,codec_type", "-of", "json", str(source)]
    )
    try:
        streams = json.loads(probe.stdout)["streams"]
        if probe.stderr.strip() or not isinstance(streams, list):
            raise ValueError("invalid stream inventory")
        indices = set()
        for stream in streams:
            index = stream["index"]
            if type(index) is not int or index < 0 or index in indices:
                raise ValueError("invalid or duplicate stream index")
            indices.add(index)
            if not isinstance(stream["codec_type"], str):
                raise ValueError("invalid stream type")
    except (ValueError, KeyError, TypeError) as error:
        raise FixSeekError(f"ffprobe returned an invalid stream inventory: {source}") from error

    ordered = [stream for kind in ("video", "audio") for stream in streams if stream["codec_type"] == kind]
    if not ordered:
        raise FixSeekError(f"ffprobe found no A/V streams: {source}")

    # A still attached picture mixed with timed streams can stall ffmpeg's
    # output scheduling while demux queues grow to EOF. Thread caps alone do
    # not fix that: decode each stream in its own process, without truncation.
    hashes = []
    for stream in ordered:
        result = _run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                "-i", str(source), "-map", f"0:{stream['index']}",
                "-threads", "1", "-f", "streamhash", "-hash", "md5", "-",
            ]
        )
        lines = result.stdout.splitlines()
        match = _HASH_LINE.fullmatch(lines[0].strip()) if len(lines) == 1 else None
        if (
            result.stderr.strip()
            or match is None
            or not lines[0].strip().startswith("0,")
            or match.group(1) != stream["codec_type"][0]
        ):
            raise FixSeekError(
                f"ffmpeg returned invalid hash output for stream {stream['index']}: {source}"
            )
        hashes.append((match.group(1), match.group(2).lower()))
    return tuple(hashes)


_DYNAMIC_TRACK_PROPERTIES = {
    "minimum_timestamp",
    "num_index_entries",
    "tag_bps",
    "tag_duration",
    "tag_number_of_bytes",
    "tag_number_of_frames",
}
_STATISTICS_TAGS = {
    "BPS",
    "DURATION",
    "NUMBER_OF_BYTES",
    "NUMBER_OF_FRAMES",
    "_STATISTICS_TAGS",
    "_STATISTICS_WRITING_APP",
    "_STATISTICS_WRITING_DATE_UTC",
}
# mkvmerge derives these from the container it writes: ``default_duration`` is
# recomputed from the track's timestamps and ``content_encoding_algorithms``
# reports the container-level encoding it chose. Neither describes media or
# track metadata -- the decoded A/V hashes and the extracted non-A/V payload
# hashes already cover everything they could conceal -- so a muxer that states
# them where the source stayed silent must not trip the integrity gate.
_DERIVED_TRACK_PROPERTIES = {
    "default_duration",
    "content_encoding_algorithms",
}


@lru_cache(maxsize=None)
def _language_index(mkvmerge: str) -> dict[str, str]:
    """Map every ISO-639 spelling mkvmerge knows to its canonical spelling."""

    index: dict[str, str] = {}
    for line in _run([mkvmerge, "--list-languages"]).stdout.splitlines():
        columns = [column.strip().strip("'") for column in line.split("|")]
        if len(columns) < 4 or not re.fullmatch(r"[a-z]{2,3}", columns[1]):
            continue
        for column in columns[1:4]:
            if re.fullmatch(r"[a-z]{2,3}", column):
                index.setdefault(column, columns[1])
    if not index:
        raise FixSeekError(f"{mkvmerge} --list-languages listed no usable languages")
    return index


def _canonical_language_tag(
    value: str | None, *, legacy: str | None, mkvmerge: str
) -> str | None:
    """Collapse interchangeable ISO-639 spellings into one comparable form.

    mkvmerge records the legacy code in ``language`` and may write either the
    two- or the three-letter spelling in ``language_ietf`` -- and other muxers
    do the reverse -- so a plain stream copy can restate ``eng`` as ``en``
    without changing anything about the track. Compare both spellings in
    mkvmerge's own canonical spelling while keeping region and script subtags,
    which carry information the legacy code cannot express.
    """

    text = value or legacy
    if not isinstance(text, str) or not text:
        return text
    primary, *rest = text.split("-")
    canonical = _language_index(mkvmerge).get(primary.lower(), primary.lower())
    return "-".join([canonical, *rest])


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_tree(directory: Path) -> str:
    """Hash every file a single mkvextract target produced, name included.

    VobSub and other multi-file codecs expand one track into several sidecar
    files (payload.idx + payload.sub). Hashing only a single assumed filename
    both crashes and, worse, could silently ignore a companion file, so the
    digest covers each produced file keyed by its path relative to the target.
    """

    digest = hashlib.sha256()
    for child in sorted(
        (item for item in directory.rglob("*") if item.is_file()),
        key=lambda item: item.relative_to(directory).as_posix(),
    ):
        name = child.relative_to(directory).as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(bytes.fromhex(_sha256(child)))
    return digest.hexdigest()


# Only auto-generated identifiers may be dropped. IETF chapter language tags
# carry region/script information and MUST NOT be discarded.
_MKVMERGE_CHAPTER_AUTO_TAGS: frozenset[str] = frozenset(
    {"EditionUID", "ChapterUID"}
)


def _canonical_chapter_languages(display: ET.Element, *, mkvmerge: str) -> None:
    """Compare equivalent language spellings without hiding language loss.

    Matroska permits several languages per ChapterDisplay. mkvmerge may add a
    legacy primary-language counterpart to an existing IETF tag, or vice versa.
    Keep every full IETF tag; only collapse legacy counterparts whose primary
    language is already represented. Unmatched legacy languages stay explicit,
    including contradictory legacy/IETF combinations.
    """
    language_tags = {"ChapterLanguage", "ChapLanguageIETF"}
    children = [child for child in display if child.tag in language_tags]
    if not children:
        return
    # Unknown nested/attributed language fields are not normal Matroska XML;
    # leave them untouched rather than accidentally erase unsupported metadata.
    if any(child.attrib or len(child) or not child.text for child in children):
        return
    legacy = {
        _canonical_language_tag(child.text, legacy=None, mkvmerge=mkvmerge).lower()
        for child in children if child.tag == "ChapterLanguage"
    }
    ietf = {
        _canonical_language_tag(child.text, legacy=None, mkvmerge=mkvmerge).lower()
        for child in children if child.tag == "ChapLanguageIETF"
    }
    primary = {tag.split("-", 1)[0] for tag in ietf}
    effective = ietf | (legacy - primary)
    for child in children:
        display.remove(child)
    for tag in sorted(effective):
        ET.SubElement(display, "ChapLanguageIETF").text = tag


def _normalize_chapter_element(elem: ET.Element) -> None:
    """Strip text/tail whitespace in-place (mkvextract indentation varies)."""
    elem.text = (elem.text or "").strip() or None
    elem.tail = (elem.tail or "").strip() or None
    for child in elem:
        _normalize_chapter_element(child)


def _semantic_chapters_sha256(
    chapters_file: Path, *, mkvmerge: str = "mkvmerge"
) -> str:
    """Hash chapter structure, text, timing and full language information.

    Only generated identifiers and equivalent legacy/IETF language spellings
    are normalized. Region/script subtags, additional languages, contradictory
    language fields, chapter order and every other chapter field remain covered.
    """
    tree = ET.parse(chapters_file)
    root = tree.getroot()
    _normalize_chapter_element(root)
    for display in root.iter("ChapterDisplay"):
        _canonical_chapter_languages(display, mkvmerge=mkvmerge)
    parent_map = {child: parent for parent in root.iter() for child in parent}
    removals = [
        (parent_map[elem], elem)
        for elem in list(root.iter())
        if elem.tag in _MKVMERGE_CHAPTER_AUTO_TAGS and elem in parent_map
    ]
    for parent, elem in removals:
        parent.remove(elem)
    canonical = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _stable_sha256(
    path: Path,
) -> tuple[str, tuple[int, int, int, int, int], bool]:
    descriptor = os.open(
        path,
        os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        before = _stat_identity(os.fstat(descriptor))
        digest = hashlib.sha256()
        while chunk := os.read(descriptor, 1024 * 1024):
            digest.update(chunk)
        after = _stat_identity(os.fstat(descriptor))
        named = _stat_identity(os.stat(path, follow_symlinks=False))
        return digest.hexdigest(), after, before == after == named
    finally:
        os.close(descriptor)


def _semantic_tags(path: Path, *, mkvextract: str, temporary: Path) -> list[str]:
    tags_file = temporary / "tags.xml"
    _run([mkvextract, str(path), "tags", str(tags_file)])
    if not tags_file.exists() or tags_file.stat().st_size == 0:
        return []

    def simple_value(simple: ET.Element) -> tuple:
        name = simple.findtext("Name") or ""
        fields = tuple(
            sorted(
                (child.tag, child.text or "")
                for child in simple
                if child.tag not in {"Simple", "Name"}
            )
        )
        children = tuple(
            sorted(simple_value(child) for child in simple.findall("Simple"))
        )
        return name, fields, children

    root = ET.parse(tags_file).getroot()
    result: list[str] = []
    for tag in root.findall("Tag"):
        targets = tag.find("Targets")
        # Matroska TargetTypeValue defaults to 50. mkvmerge omits that
        # explicit default; retain every other target field and non-default
        # level so genuine target loss or retargeting still fails integrity.
        # https://www.matroska.org/technical/elements.html#targettypevalue-element
        target_fields = tuple(
            sorted(
                (child.tag, child.text or "")
                for child in (targets if targets is not None else [])
                if not (
                    child.tag == "TargetTypeValue"
                    and (child.text or "").strip() == "50"
                    and not child.attrib
                    and not len(child)
                )
            )
        )
        simple_fields = tuple(
            sorted(
                value
                for simple in tag.findall("Simple")
                if (value := simple_value(simple))[0] not in _STATISTICS_TAGS
            )
        )
        if simple_fields:
            result.append(json.dumps((target_fields, simple_fields), sort_keys=True))
    return sorted(result)


def supplemental_manifest(
    path: Path | str,
    *,
    mkvmerge: str = "mkvmerge",
    mkvextract: str = "mkvextract",
) -> dict:
    """Hash non-A/V payloads and stable Matroska structure omitted by streamhash."""

    source = Path(path)
    try:
        identified = json.loads(_run([mkvmerge, "-J", str(source)]).stdout)
    except json.JSONDecodeError as error:
        raise FixSeekError(f"mkvmerge returned invalid JSON for {source}") from error
    container = identified.get("container") or {}
    properties = container.get("properties") or {}
    if (
        identified.get("errors")
        or not properties.get("is_providing_timestamps")
        or not container.get("recognized")
        or not container.get("supported")
    ):
        raise FixSeekError(f"mkvmerge could not identify a supported timed Matroska: {source}")

    tracks = identified.get("tracks")
    attachments = identified.get("attachments")
    if not isinstance(tracks, list) or not isinstance(attachments, list):
        raise FixSeekError(f"mkvmerge returned malformed tracks/attachments for {source}")

    stable_tracks = []
    for track in tracks:
        track_properties = track.get("properties") or {}
        stable_properties = {
            key: value
            for key, value in track_properties.items()
            if key not in _DYNAMIC_TRACK_PROPERTIES
            and key not in _DERIVED_TRACK_PROPERTIES
            and not key.startswith("tag__statistics_")
        }
        # mkvmerge restates the language in an equivalent ISO-639 spelling.
        # Canonicalize both spellings while still preserving real tags such as
        # es-MX that carry information beyond the legacy three letters.
        stable_properties["language"] = _canonical_language_tag(
            stable_properties.get("language"), legacy=None, mkvmerge=mkvmerge
        )
        stable_properties["language_ietf"] = _canonical_language_tag(
            stable_properties.get("language_ietf"),
            legacy=stable_properties.get("language"),
            mkvmerge=mkvmerge,
        )
        stable_tracks.append(
            {
                "id": track.get("id"),
                "type": track.get("type"),
                "codec": track.get("codec"),
                "properties": stable_properties,
            }
        )

    with tempfile.TemporaryDirectory(prefix="fixseek-manifest-") as directory:
        temporary = Path(directory)
        non_av = [track for track in tracks if track.get("type") not in {"audio", "video"}]
        non_av_directories: dict[object, Path] = {}
        extract_targets: list[str] = []
        for track in non_av:
            track_directory = temporary / f"track-{track['id']}"
            track_directory.mkdir()
            non_av_directories[track["id"]] = track_directory
            extract_targets.append(f"{track['id']}:{track_directory / 'payload'}")
        if extract_targets:
            _run([mkvextract, str(source), "tracks", *extract_targets])
        for track_id, track_directory in non_av_directories.items():
            if not any(child.is_file() for child in track_directory.rglob("*")):
                raise FixSeekError(
                    f"mkvextract produced no payload for track {track_id}: {source}"
                )

        attachment_paths = {
            attachment["id"]: temporary / f"attachment-{attachment['id']}.bin"
            for attachment in attachments
        }
        if attachment_paths:
            _run(
                [
                    mkvextract,
                    str(source),
                    "attachments",
                    *(
                        f"{attachment_id}:{output}"
                        for attachment_id, output in attachment_paths.items()
                    ),
                ]
            )

        chapter_hash = None
        if identified.get("chapters"):
            chapters_file = temporary / "chapters.xml"
            _run([mkvextract, str(source), "chapters", str(chapters_file)])
            chapter_hash = _semantic_chapters_sha256(chapters_file, mkvmerge=mkvmerge)

        semantic_tags = _semantic_tags(
            source, mkvextract=mkvextract, temporary=temporary
        )
        return {
            "segment_uid": properties.get("segment_uid"),
            "tracks": stable_tracks,
            "non_av_content": {
                str(track_id): _sha256_tree(directory)
                for track_id, directory in non_av_directories.items()
            },
            "attachments": [
                {
                    **attachment,
                    "sha256": _sha256(attachment_paths[attachment["id"]]),
                }
                for attachment in attachments
            ],
            "chapters_sha256": chapter_hash,
            "semantic_tags": semantic_tags,
        }


def _stat_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


@contextmanager
def _lock_current_path(path: Path) -> Iterator[tuple[int, int, int, int, int]]:
    """Lock the inode currently named by path, retrying across atomic replaces."""

    while True:
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as error:
            raise FixSeekError(f"cannot open for locking: {path}: {error}") from error
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            opened = os.fstat(descriptor)
            current = path.stat()
            if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                continue
            yield _stat_identity(opened)
            return
        finally:
            os.close(descriptor)


def _copy_metadata(source: Path, target: Path) -> None:
    source_stat = source.stat()
    try:
        os.chown(target, source_stat.st_uid, source_stat.st_gid)
    except PermissionError as error:
        target_stat = target.stat()
        if (target_stat.st_uid, target_stat.st_gid) != (
            source_stat.st_uid,
            source_stat.st_gid,
        ):
            raise FixSeekError(f"cannot preserve ownership on {target}: {error}") from error
    os.chmod(target, stat.S_IMODE(source_stat.st_mode))
    os.utime(target, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))

    try:
        attributes = os.listxattr(source)
    except OSError as error:
        raise FixSeekError(f"cannot enumerate xattrs on {source}: {error}") from error
    for name in attributes:
        try:
            os.setxattr(target, name, os.getxattr(source, name))
        except OSError as error:
            raise FixSeekError(f"cannot preserve xattr {name!r} on {target}: {error}") from error


def _sync_file_and_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _rename_exchange(first: Path, second: Path) -> None:
    """Atomically exchange two paths with Linux renameat2."""

    renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if renameat2 is None:
        raise FixSeekError("libc has no renameat2; refusing non-atomic replacement")
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    at_fdcwd = -100
    rename_exchange = 2
    if (
        renameat2(
            at_fdcwd,
            os.fsencode(first),
            at_fdcwd,
            os.fsencode(second),
            rename_exchange,
        )
        != 0
    ):
        error_number = ctypes.get_errno()
        raise FixSeekError(
            f"atomic rename exchange failed: {os.strerror(error_number)}"
        )


def _same_stable_identity(
    first: tuple[int, int, int, int, int],
    second: tuple[int, int, int, int, int],
) -> bool:
    return first[:4] == second[:4]


def _finish_exchange(
    source: Path,
    replacement: Path,
    expected_identity: tuple[int, int, int, int, int],
    expected_digest: str,
    replacement_identity: tuple[int, int, int, int, int],
    replacement_digest: str,
) -> None:
    """Classify an already-exchanged pair; unknown files are never deleted."""

    displaced_digest, displaced_identity, displaced_stable = _stable_sha256(
        replacement
    )
    installed_digest, installed_identity, installed_stable = _stable_sha256(source)
    displaced_is_expected = (
        displaced_stable
        and _same_stable_identity(displaced_identity, expected_identity)
        and displaced_digest == expected_digest
    )
    installed_is_replacement = (
        installed_stable
        and _same_stable_identity(installed_identity, replacement_identity)
        and installed_digest == replacement_digest
    )

    if displaced_is_expected:
        # The expected old source was displaced. A writer may still have won
        # immediately after the exchange; only report success while our exact
        # output remains canonical at the stable-hash linearization point.
        replacement.unlink()
        if not installed_is_replacement:
            raise FixSeekResolvedRace(
                f"source changed immediately after repair; newer file retained: {source}"
            )
        return

    # A writer changed the source in the tiny pre-exchange window. Roll back
    # only when our exact output is still canonical. Unknown identities or
    # bytes are preserved instead of being moved and then deleted.
    if not installed_is_replacement:
        raise FixSeekRacePreserved(
            f"multiple writers raced repair; files preserved at {source} and {replacement}"
        )

    _rename_exchange(replacement, source)
    restored_identity = _stat_identity(source.stat())
    rollback_digest, rolled_back_output, rollback_stable = _stable_sha256(
        replacement
    )
    rollback_is_our_output = (
        rollback_stable
        and _same_stable_identity(rolled_back_output, replacement_identity)
        and rollback_digest == replacement_digest
    )
    if not _same_stable_identity(restored_identity, displaced_identity) or not rollback_is_our_output:
        raise FixSeekRacePreserved(
            f"writer raced repair rollback; files preserved at {source} and {replacement}"
        )
    replacement.unlink()
    raise FixSeekResolvedRace(
        f"source raced the atomic exchange; newer file retained: {source}"
    )


def _install_if_current(
    source: Path,
    replacement: Path,
    expected_identity: tuple[int, int, int, int, int],
    expected_digest: str,
) -> None:
    """Atomically install replacement without deleting any racing writer's file."""

    if _stat_identity(source.stat()) != expected_identity:
        raise FixSeekError(f"source changed during verification; newer file retained: {source}")

    replacement_digest, replacement_identity, replacement_stable = _stable_sha256(
        replacement
    )
    if not replacement_stable:
        raise FixSeekError(f"replacement changed before installation: {replacement}")

    _rename_exchange(replacement, source)
    try:
        _finish_exchange(
            source,
            replacement,
            expected_identity,
            expected_digest,
            replacement_identity,
            replacement_digest,
        )
    except (FixSeekRacePreserved, FixSeekResolvedRace):
        raise
    except Exception as error:
        raise FixSeekRacePreserved(
            f"post-exchange verification failed; files preserved at {source} and {replacement}: {error}"
        ) from error


def repair(
    path: Path | str,
    *,
    mkvinfo: str = "mkvinfo",
    mkvmerge: str = "mkvmerge",
    mkvidentify: str = "mkvmerge",
    mkvextract: str = "mkvextract",
    ffmpeg: str = "ffmpeg",
) -> str:
    """Repair one file atomically, returning repaired or already-seekable."""

    source = Path(path).resolve(strict=True)
    if source.suffix.lower() != ".mkv":
        raise FixSeekError(f"not a Matroska filename: {source}")

    with _lock_current_path(source) as source_identity:
        if is_seekable(source, mkvinfo=mkvinfo):
            return "already-seekable"

        before_file_digest, hashed_identity, hash_stable = _stable_sha256(source)
        if not hash_stable or hashed_identity != source_identity:
            raise FixSeekError(f"source changed during initial hash: {source}")
        before_hashes = stream_hashes(source, ffmpeg=ffmpeg)
        before_supplemental = supplemental_manifest(
            source, mkvmerge=mkvidentify, mkvextract=mkvextract
        )
        temporary_directory = Path(
            tempfile.mkdtemp(prefix=f".{source.name}.fixseek-", dir=source.parent)
        )
        temporary = temporary_directory / "output.mkv"
        preserve_recovery = False
        try:
            remux_command = [mkvmerge, "-q"]
            if segment_uid := before_supplemental.get("segment_uid"):
                remux_command.extend(["--segment-uid", segment_uid])
            remux_command.extend(["-o", str(temporary), str(source)])
            _run(remux_command)
            if not is_seekable(temporary, mkvinfo=mkvinfo):
                raise FixSeekError(f"mkvmerge output is still non-seekable: {source}")
            after_hashes = stream_hashes(temporary, ffmpeg=ffmpeg)
            if after_hashes != before_hashes:
                raise FixSeekError(
                    f"A/V stream hash mismatch; original retained: {source} "
                    f"before={before_hashes} after={after_hashes}"
                )
            after_supplemental = supplemental_manifest(
                temporary, mkvmerge=mkvidentify, mkvextract=mkvextract
            )
            if before_supplemental["segment_uid"] is None:
                after_supplemental["segment_uid"] = None
            if after_supplemental != before_supplemental:
                raise FixSeekError(
                    f"non-A/V payload or Matroska metadata mismatch; original retained: {source}"
                )
            _copy_metadata(source, temporary)
            _sync_file_and_directory(temporary)
            _install_if_current(
                source, temporary, source_identity, before_file_digest
            )
            _sync_file_and_directory(source)
        except FixSeekRacePreserved:
            preserve_recovery = True
            raise
        finally:
            if not preserve_recovery:
                temporary.unlink(missing_ok=True)
                temporary_directory.rmdir()
    return "repaired"


def self_test(
    *,
    mkvinfo: str = "mkvinfo",
    mkvmerge: str = "mkvmerge",
    mkvidentify: str = "mkvmerge",
    mkvextract: str = "mkvextract",
    ffmpeg: str = "ffmpeg",
) -> None:
    """Exercise the real toolchain on ffmpeg's non-seekable Matroska output."""

    with tempfile.TemporaryDirectory(prefix="fixseek-self-test-") as directory:
        broken = Path(directory) / "bad.mkv"
        command = [
            ffmpeg,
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
            "-f",
            "matroska",
            "pipe:1",
        ]
        environment = os.environ.copy()
        environment.update({"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"})
        try:
            with broken.open("wb") as output:
                subprocess.run(
                    command,
                    check=True,
                    stdout=output,
                    stderr=subprocess.PIPE,
                    env=environment,
                )
        except FileNotFoundError as error:
            raise FixSeekError(f"required executable is missing: {ffmpeg}") from error
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or b"no diagnostic output").decode(errors="replace").strip()
            raise FixSeekError(
                f"{ffmpeg} self-test fixture failed with rc={error.returncode}: {detail}"
            ) from error

        if is_seekable(broken, mkvinfo=mkvinfo):
            raise FixSeekError("self-test fixture unexpectedly started seekable")
        if (
            repair(
                broken,
                mkvinfo=mkvinfo,
                mkvmerge=mkvmerge,
                mkvidentify=mkvidentify,
                mkvextract=mkvextract,
                ffmpeg=ffmpeg,
            )
            != "repaired"
            or not is_seekable(broken, mkvinfo=mkvinfo)
        ):
            raise FixSeekError("self-test remux did not produce a seekable file")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="classify without changing files")
    mode.add_argument("--apply", action="store_true", help="repair broken files atomically")
    mode.add_argument("--self-test", action="store_true", help="exercise the complete toolchain")
    parser.add_argument("--mkvinfo", default="mkvinfo")
    parser.add_argument("--mkvmerge", default="mkvmerge", help="remux executable")
    parser.add_argument("--mkvidentify", default="mkvmerge", help="identify executable")
    parser.add_argument("--mkvextract", default="mkvextract")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("files", nargs="*", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.self_test:
        if arguments.files:
            parser.error("--self-test does not accept files")
        try:
            self_test(
                mkvinfo=arguments.mkvinfo,
                mkvmerge=arguments.mkvmerge,
                mkvidentify=arguments.mkvidentify,
                mkvextract=arguments.mkvextract,
                ffmpeg=arguments.ffmpeg,
            )
        except (FixSeekError, OSError) as error:
            print(f"self-test error\t{error}", file=sys.stderr)
            return 2
        print("self-test ok")
        return 0
    if not arguments.files:
        parser.error("--check and --apply require at least one file")

    found_broken = False
    had_error = False
    for path in arguments.files:
        try:
            if arguments.check:
                verdict = "seekable" if is_seekable(path, mkvinfo=arguments.mkvinfo) else "broken"
                found_broken |= verdict == "broken"
            else:
                verdict = repair(
                    path,
                    mkvinfo=arguments.mkvinfo,
                    mkvmerge=arguments.mkvmerge,
                    mkvidentify=arguments.mkvidentify,
                    mkvextract=arguments.mkvextract,
                    ffmpeg=arguments.ffmpeg,
                )
            print(f"{verdict}\t{path}")
        except (FixSeekError, OSError) as error:
            had_error = True
            print(f"error\t{path}\t{error}", file=sys.stderr)
    if had_error:
        return 2
    if arguments.check and found_broken:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
