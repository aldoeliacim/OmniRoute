// The file list `npm pack` would ship, from npm's own npm-packlist and Arborist (what
// `npm pack` itself uses), without building the tarball. Prints the `npm pack --dry-run
// --json` shape the release scripts read: [{ "files": [{ "path": ... }] }].
// Usage: node pack-files.cjs <npm-root>   (cwd = package root)
"use strict";
const path = require("node:path");
const npmRoot = process.argv[2];
const Arborist = require(path.join(npmRoot, "node_modules", "@npmcli", "arborist"));
const packlist = require(path.join(npmRoot, "node_modules", "npm-packlist"));

(async () => {
  const tree = await new Arborist({ path: process.cwd() }).loadVirtual();
  const files = (await packlist(tree)).map((p) => p.replace(/^\.\//, "")).sort();
  process.stdout.write(JSON.stringify([{ files: files.map((p) => ({ path: p })) }]) + "\n");
})().catch((error) => {
  process.stderr.write(`pack-files: ${error && error.stack ? error.stack : error}\n`);
  process.exit(1);
});
