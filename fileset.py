#!/usr/bin/env python3
"""Compare the deployed artifact's non-node_modules file set with a lane's packed set."""
import json
import os
import sys
from collections import Counter
from pathlib import Path

lane, ref = Path(sys.argv[1]), Path(sys.argv[2])
text = (lane / "pack_list.log").read_text()
packed = {f["path"] for f in json.loads(text[text.index("["):])[0]["files"]}
deployed = set()
for root, dirs, files in os.walk(ref):
    rel_root = os.path.relpath(root, ref)
    if rel_root == "node_modules" or rel_root.startswith("node_modules" + os.sep):
        dirs[:] = []
        continue
    if rel_root == ".":
        dirs[:] = [d for d in dirs if d != "node_modules"]
    for f in files:
        deployed.add(os.path.normpath(os.path.join(rel_root, f)))
only_dep = sorted(deployed - packed)
only_pack = sorted(packed - deployed)
print(json.dumps({"packed": len(packed), "deployed_non_node_modules": len(deployed),
                  "only_deployed": len(only_dep), "only_packed": len(only_pack)}))
top = Counter(p.split("/")[0] + ("/" + p.split("/")[1] if "/" in p else "") for p in only_dep)
print("only_deployed by prefix:", top.most_common(25))
for p in only_dep[:25]:
    print("  ONLY_DEPLOYED", p)
for p in only_pack[:25]:
    print("  ONLY_PACKED", p)
