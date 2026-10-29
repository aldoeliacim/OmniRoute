#!/usr/bin/env python3
"""Create fresh private Next runtime material without replacing existing files."""
import argparse
import base64
import grp
import json
import os
from pathlib import Path
import secrets
import stat


def provision(directory: Path, manifest: Path, action_manifest: Path, service_gid: int) -> None:
    if os.geteuid() != 0:
        raise PermissionError("provisioning must run as root")
    if not directory.is_absolute() or directory == Path("/"):
        raise ValueError("destination must be an absolute non-root path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory_fd = os.open(directory, flags)
    try:
        info = os.fstat(directory_fd)
        if info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022:
            raise PermissionError("destination must be root-owned and not group/world writable")
        reference = json.loads(manifest.read_text(encoding="utf-8"))
        public_action_key = json.loads(action_manifest.read_text(encoding="utf-8")).get("encryptionKey")
        if not isinstance(public_action_key, str) or not public_action_key:
            raise ValueError("missing public Server Actions build key")
        preview = reference.get("preview")
        fields = {"previewModeId", "previewModeSigningKey", "previewModeEncryptionKey"}
        if not isinstance(preview, dict) or set(preview) != fields:
            raise ValueError("unexpected preview manifest shape")
        for name in ("environment", "prerender-manifest.json"):
            try:
                os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(f"refusing to replace existing {name}")
        public = dict(preview)
        private = {"previewModeId": secrets.token_hex(16),
                   "previewModeSigningKey": secrets.token_hex(32),
                   "previewModeEncryptionKey": secrets.token_hex(32)}
        if any(private[name] == public[name] for name in fields):
            raise RuntimeError("generated preview value matches public release")
        reference["preview"] = private
        encoded = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
        if encoded == public_action_key:
            raise RuntimeError("generated Server Actions key matches public release")
        action_file = "NEXT_SERVER_ACTIONS_ENCRYPTION_KEY=" + encoded + "\n"
        new_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open("environment", new_flags, 0o600, dir_fd=directory_fd)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(action_file)
            stream.flush()
            os.fsync(stream.fileno())
        fd = os.open("prerender-manifest.json", new_flags, 0o640, dir_fd=directory_fd)
        os.fchown(fd, 0, service_gid)
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(reference, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--action-manifest", type=Path, required=True)
    parser.add_argument("--service-group", required=True)
    args = parser.parse_args()
    provision(args.directory, args.manifest, args.action_manifest, grp.getgrnam(args.service_group).gr_gid)
    print("private_runtime_material_created=pass")


if __name__ == "__main__":
    main()
