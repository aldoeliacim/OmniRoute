'use strict';
// A syntactic false-positive requires the complete detector span to be an
// executable identifier/member AST node, never a string or comment. This is a
// classifier only: callers must independently authenticate the parser and the
// scanner and fail closed for every unclassified finding.
const fs = require('node:fs');
const parser = require(process.argv[2]);
function isSimpleMember(node) {
  return node?.type === 'MemberExpression' && !node.computed &&
    node.object?.type === 'Identifier' && node.property?.type === 'Identifier';
}
function classify({source, match, secret, line, rule}) {
  if (rule !== 'generic-api-key' || typeof source !== 'string' ||
      typeof match !== 'string' || !match || typeof secret !== 'string' || !secret ||
      !Number.isInteger(line) || line < 1 || match.includes('\n') || secret.includes('\n')) return false;
  const lines = source.split('\n');
  if (line > lines.length) return false;
  const current = lines[line - 1];
  const matchStart = current.indexOf(match);
  if (matchStart < 0 || current.indexOf(match, matchStart + 1) !== -1) return false;
  const within = match.indexOf(secret);
  if (within < 0 || match.indexOf(secret, within + 1) !== -1) return false;
  let start = matchStart + within;
  for (let i = 0; i < line - 1; i++) start += lines[i].length + 1;
  const end = start + secret.length;
  let ast;
  try { ast = parser.parse(source, {sourceType:'unambiguous', allowAwaitOutsideFunction:true, allowReturnOutsideFunction:true}); }
  catch (_) { return false; }
  const stack = [ast];
  while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node !== 'object') continue;
    if (node.start === start && node.end === end) {
      if (isSimpleMember(node)) return true;
      if (node.type === 'VariableDeclarator' && node.id?.type === 'Identifier' && isSimpleMember(node.init)) return true;
    }
    for (const value of Object.values(node)) {
      if (Array.isArray(value)) {
        for (const item of value) if (item && typeof item.type === 'string') stack.push(item);
      } else if (value && typeof value.type === 'string') stack.push(value);
    }
  }
  return false;
}
try {
  const data = JSON.parse(fs.readFileSync(0, 'utf8'));
  process.stdout.write(JSON.stringify({nonliteral: classify(data)}) + '\n');
} catch (_) { process.stderr.write('invalid classifier input\n'); process.exitCode = 1; }
