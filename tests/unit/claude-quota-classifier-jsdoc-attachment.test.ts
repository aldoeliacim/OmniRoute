// Reviewer LOW: a `const` sat between the JSDoc of `isClaudeWeeklyQuota429Signal` and
// the function, so the weekly-provenance doc was detached from the function it
// documents. This test parses the real source with the TypeScript compiler and checks
// the JSDoc that is attached to the function declaration itself. Source-only check; no
// behaviour is exercised here.

import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

const SOURCE = path.resolve(
  import.meta.dirname,
  "../../open-sse/services/usage/claudeQuota.ts"
);

function attachedJsDoc(sourceText: string, fnName: string): string[] {
  const sf = ts.createSourceFile(SOURCE, sourceText, ts.ScriptTarget.Latest, true);
  let docs: string[] = [];
  sf.forEachChild((node) => {
    if (ts.isFunctionDeclaration(node) && node.name?.text === fnName) {
      docs = (ts.getJSDocCommentsAndTags(node) as ts.JSDoc[])
        .filter((d) => ts.isJSDoc(d))
        .map((d) => (typeof d.comment === "string" ? d.comment : ""));
    }
  });
  return docs;
}

test("RED-DOC: the weekly-provenance JSDoc is attached to isClaudeWeeklyQuota429Signal", () => {
  const text = fs.readFileSync(SOURCE, "utf8");
  const docs = attachedJsDoc(text, "isClaudeWeeklyQuota429Signal");
  assert.equal(docs.length, 1, "exactly one JSDoc block must attach to the function");
  assert.match(
    docs[0],
    /weekly reset event cannot release/,
    "the attached JSDoc must be the weekly-provenance doc"
  );
});
