// Build a worktree's test-impact map with the parse-once builder (pinned copy of the
// upstream proposal) into the file CI writes. The builder runs from a temporary tree whose
// lib/ and node_modules are the worktree's own, so the worktree's path-literal extractor and
// globber are the ones used.
//
// The map is written without ever building it as one string: it serialises to about half a
// GiB, past V8's string limit, so a single JSON.stringify dies with "RangeError: Invalid
// string length". When the worktree's own builder exports writeTestImpactMap (upstream
// #19220) its writer is used, so the bytes are the ones CI writes; older worktrees get the
// same compact streaming format from writeMapStreaming below.
// Usage: node build-test-impact-map.mjs <worktree>
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const WRITE_CHUNK_CHARS = 1024 * 1024;

function writeJsonValue(write, value) {
  if (Array.isArray(value)) {
    write("[");
    for (let i = 0; i < value.length; i += 1) {
      if (i > 0) write(",");
      writeJsonValue(write, value[i]);
    }
    write("]");
    return;
  }
  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value);
    if (entries.length === 0) {
      write("{}");
      return;
    }
    write("{");
    entries.forEach(([key, entryValue], index) => {
      if (index > 0) write(",");
      write(JSON.stringify(key) + ":");
      writeJsonValue(write, entryValue);
    });
    write("}");
    return;
  }
  write(JSON.stringify(value));
}

/** Upstream #19220's format: top-level entries on their own lines, nested values compact. */
export function writeMapStreaming(out, map) {
  const fd = fs.openSync(out, "w");
  let pending = "";
  const flush = () => {
    if (pending) fs.writeFileSync(fd, pending);
    pending = "";
  };
  const write = (text) => {
    pending += text;
    if (pending.length >= WRITE_CHUNK_CHARS) flush();
  };
  try {
    write("{");
    Object.entries(map).forEach(([key, value], index) => {
      write((index > 0 ? ",\n" : "\n") + JSON.stringify(key) + ":");
      writeJsonValue(write, value);
    });
    write("\n}\n");
    flush();
  } finally {
    fs.closeSync(fd);
  }
}

export async function worktreeWriter(root) {
  const own = path.join(root, "scripts/quality/build-test-impact-map.mjs");
  if (
    !fs.existsSync(own) ||
    !/export function writeTestImpactMap\b/.test(fs.readFileSync(own, "utf8"))
  ) {
    return null;
  }
  const mod = await import(pathToFileURL(own).href);
  return typeof mod.writeTestImpactMap === "function" ? mod.writeTestImpactMap : null;
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  const root = path.resolve(process.argv[2] || ".");
  const pinned = path.join(
    path.dirname(fileURLToPath(import.meta.url)),
    "impact-map-parse-once.mjs"
  );
  const tmp = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), "impact-map-"));
  try {
    fs.mkdirSync(path.join(tmp, "scripts/quality"), { recursive: true });
    fs.symlinkSync(path.join(root, "scripts/quality/lib"), path.join(tmp, "scripts/quality/lib"));
    fs.symlinkSync(path.join(root, "node_modules"), path.join(tmp, "node_modules"));
    const builder = path.join(tmp, "scripts/quality/build-test-impact-map.mjs");
    fs.copyFileSync(pinned, builder);
    const { buildTestImpactMap } = await import(pathToFileURL(builder).href);
    const { testFileCount, ...map } = buildTestImpactMap(root);
    const out = path.join(root, "config/quality/test-impact-map.json");
    const own = await worktreeWriter(root);
    (own ?? writeMapStreaming)(out, map);
    console.log(
      `test-impact-map: ${Object.keys(map.sources).length} source files + ${Object.keys(map.artifacts).length} artifact files mapped from ${testFileCount} test files (${own ? "worktree" : "driver"} writer)`
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}
