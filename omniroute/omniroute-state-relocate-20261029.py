#!/usr/bin/env python3
"""Validate migrated state symlinks and relocate in-tree source absolute links.

Run only on a private, quiescent destination staging tree. Validation happens
before the first modification; rerunning after interruption is idempotent.
"""
import argparse
import os
from pathlib import Path, PurePosixPath
import secrets


def plan(root: Path, source_prefix: PurePosixPath):
    root = root.resolve(strict=True)
    if root == Path("/") or not root.is_dir():
        raise ValueError("state root must be a non-root directory")
    if not source_prefix.is_absolute() or str(source_prefix) == "/" or ".." in source_prefix.parts:
        raise ValueError("source prefix must be an absolute non-root path")
    changes = []
    links = 0
    for directory, names, files in os.walk(root, followlinks=False):
        for name in names + files:
            link = Path(directory, name)
            if not link.is_symlink():
                continue
            links += 1
            original = os.readlink(link)
            raw = PurePosixPath(original)
            if raw.is_absolute():
                try:
                    relative_source = raw.relative_to(source_prefix)
                except ValueError as exc:
                    raise ValueError(f"absolute link outside source tree: {link.relative_to(root)}") from exc
                if ".." in relative_source.parts:
                    raise ValueError(f"absolute link contains traversal: {link.relative_to(root)}")
                target = root.joinpath(*relative_source.parts)
                replacement = os.path.relpath(target, link.parent)
            else:
                target = link.parent / original
                replacement = original
            try:
                resolved = target.resolve(strict=True)
            except (FileNotFoundError, RuntimeError) as exc:
                raise ValueError(f"dangling or cyclic link: {link.relative_to(root)}") from exc
            if not resolved.is_relative_to(root):
                raise ValueError(f"link escapes staging tree: {link.relative_to(root)}")
            if raw.is_absolute():
                changes.append((link, original, replacement))
    return links, changes


def apply(root: Path, source_prefix: PurePosixPath):
    links, changes = plan(root, source_prefix)
    for link, original, replacement in changes:
        if os.readlink(link) != original:
            raise RuntimeError("link changed after validation")
        temporary = link.with_name(f".{link.name}.relocate-{secrets.token_hex(8)}")
        os.symlink(replacement, temporary)
        os.replace(temporary, link)
    verified_links, remaining = plan(root, source_prefix)
    if verified_links != links or remaining:
        raise RuntimeError("post-relocation verification failed")
    return links, len(changes)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--source-prefix", type=PurePosixPath, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        links, count = apply(args.state_root, args.source_prefix)
        print(f"validated_links={links} relocated_absolute_links={count}")
    else:
        links, changes = plan(args.state_root, args.source_prefix)
        print(f"validated_links={links} absolute_links_to_relocate={len(changes)}")


if __name__ == "__main__":
    main()
