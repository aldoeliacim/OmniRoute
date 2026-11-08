#!/usr/bin/env python3
"""Assemble a release root from a built lane, mirroring the deployed artifact's layout.
Usage: assemble.py <lane-dir> <deployed-ref> <out-dir>
Layout = npm-pack file set + build-nested node_modules (dist/node_modules,
dist/.build/next/node_modules) + every packages/* workspace, with the root node_modules taken
byte-identical from the deployed reference; then the deployed remediation exclusions.
The public-manifest sanitize/validate step is run separately by the caller."""
import json
import os
import shutil
import sys
from pathlib import Path

lane, ref, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
src = lane / "source"
text = (lane / "pack_list.log").read_text()
packed = [f["path"] for f in json.loads(text[text.index("["):])[0]["files"]]
# Deployed artifact ships the complete dist/ tree (incl. *.nft.json traces and the
# global-agent semver bin link) but no .env.example templates.
EXCLUDE = {".env.example", "dist/.env.example"}
out.mkdir(mode=0o755)  # fresh output only


def copy(rel: str) -> None:
    s, d = src / rel, out / rel
    d.parent.mkdir(parents=True, exist_ok=True)
    if s.is_symlink():
        target = os.readlink(s)
        if os.path.isabs(target):
            # npm's .bin links can be absolute into the build root. Ship npm's own
            # convention (as the deployed tree does): `../<pkg>/<path>` resolved against the
            # link's own node_modules directory. Refuse anything that does not exist there.
            parent = Path(rel).parent
            if parent.name != ".bin" or "node_modules/" not in target:
                raise SystemExit(f"unexpected absolute symlink: {rel}")
            local = os.path.join("..", target.rsplit("node_modules/", 1)[1])
            if not (src / parent / local).exists():
                raise SystemExit(f"absolute symlink has no contained local target: {rel}")
            target = local
        os.symlink(target, d)
    else:
        shutil.copy2(s, d)


n = 0
for rel in packed:
    if rel not in EXCLUDE:
        copy(rel); n += 1
# Every packages/* workspace is linked from node_modules/@omniroute/*; ship each one so
# no workspace link dangles (3.8.53 added packages/ui-kit next to browser-pool).
WORKSPACES = [
    w for w in json.loads((src / "package.json").read_text()).get("workspaces", [])
    if w.startswith("packages/")
]
for tree in ["dist", *WORKSPACES]:
    base = src / tree
    for root, dirs, files in os.walk(base, followlinks=False):
        for name in files + [d for d in dirs if (Path(root) / d).is_symlink()]:
            rel = os.path.relpath(os.path.join(root, name), src)
            if rel in EXCLUDE or (out / rel).exists() or (out / rel).is_symlink():
                continue
            copy(rel); n += 1
        dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
# Third-party packages can ship sample dotenv files (bottleneck, natural). Nothing loads
# them at runtime and the release audit forbids dotenv files anywhere, so they are left
# out of the root node_modules copy; the excluded paths are recorded for review.
dotenv_skipped: list[str] = []


def _skip_dotenv(directory: str, names: list[str]) -> list[str]:
    skipped = [n for n in names if n == ".env" or n.startswith(".env.")]
    dotenv_skipped.extend(os.path.relpath(os.path.join(directory, n), ref) for n in skipped)
    return skipped


shutil.copytree(ref / "node_modules", out / "node_modules", symlinks=True, ignore=_skip_dotenv)
(out.parent / f"{out.name}.dotenv-excluded.txt").write_text("".join(f"{p}\n" for p in sorted(dotenv_skipped)))
# Production BindPaths mount target (route cache); the only empty directory in the deployed tree.
(out / "dist/.build/next/server/route-cache").mkdir(mode=0o755)
print(json.dumps({"assembled_files_excluding_root_node_modules": n, "out": str(out)}))
