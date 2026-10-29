#!/usr/bin/env python3
"""Fail closed if a release input contains dotenv files or unsafe symlinks."""
import os
from pathlib import Path
import stat
import sys


def raise_walk_error(error: OSError) -> None:
    raise error


def audit(root: Path) -> tuple[int, int]:
    root = root.resolve(strict=True)
    if root == Path("/") or not root.is_dir():
        raise ValueError("release root must be a non-root directory")
    entries = links = 0
    for directory, names, files in os.walk(root, followlinks=False, onerror=raise_walk_error):
        for name in names + files:
            entries += 1
            path = Path(directory, name)
            if name == ".env" or name.startswith(".env."):
                raise ValueError(f"dotenv file in release: {path.relative_to(root)}")
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                links += 1
                target = os.readlink(path)
                if os.path.isabs(target):
                    raise ValueError(f"absolute symlink in release: {path.relative_to(root)}")
                try:
                    resolved = path.resolve(strict=True)
                except (FileNotFoundError, RuntimeError) as error:
                    raise ValueError(f"dangling or cyclic symlink in release: {path.relative_to(root)}") from error
                if not resolved.is_relative_to(root):
                    raise ValueError(f"symlink escapes release: {path.relative_to(root)}")
            elif not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ValueError(f"special file in release: {path.relative_to(root)}")
    return entries, links


if __name__ == "__main__":
    try:
        entries, links = audit(Path(sys.argv[1]))
        print(f"release_audit=pass entries={entries} safe_links={links}")
    except (ValueError, OSError, IndexError) as error:
        print(f"release_audit=fail {error}", file=sys.stderr)
        sys.exit(1)
