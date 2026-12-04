/* A saved edit being read back says "confirming", not "unavailable".
   Run: node scripts/test-review-closed-copy.mjs */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = fs.readFileSync(path.join(root, 'src/lib/review-closed-copy.ts'), 'utf8');
const js = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { reviewClosedReason } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));

assert.equal(reviewClosedReason({ available: true, review: {} }, false), null);
assert.equal(reviewClosedReason({ available: false, reason: 'revision_mismatch' }, true), 'pending');
assert.equal(reviewClosedReason({ available: false, reason: 'missing' }, true), 'pending');
assert.equal(reviewClosedReason({ available: false, reason: 'missing' }, false), 'unavailable');
assert.equal(reviewClosedReason({ available: false, reason: 'revision_mismatch' }, false), 'unavailable');
console.log('review-closed-copy ok');
