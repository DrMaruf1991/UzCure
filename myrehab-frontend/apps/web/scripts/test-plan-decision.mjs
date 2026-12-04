/* Approve and Reject ask for confirmation; Reject refuses an empty reason.
   Run: node scripts/test-plan-decision.mjs */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = fs.readFileSync(path.join(root, 'src/lib/plan-decision.ts'), 'utf8');
const js = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { decisionRefusal } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));

assert.equal(decisionRefusal('reject', ''), 'reasonRequired');
assert.equal(decisionRefusal('reject', '  '), 'reasonRequired');
assert.equal(decisionRefusal('reject', 'PE suspected'), null);
assert.equal(decisionRefusal('approve', ''), null);

const tsx = fs.readFileSync(path.join(root, 'src/components/doctor-plan-review-gate.tsx'), 'utf8');
const copy = tsx.slice(tsx.indexOf('const COPY = {'), tsx.indexOf('} as const;', tsx.indexOf('const COPY = {')));
const tables = copy.split(/\n  (?:en|uz|ru|'uz-Cyrl'): \{/).slice(1);
assert.equal(tables.length, 4);
for (const table of tables)
  for (const key of ['confirmApproveTitle', 'confirmApproveBody', 'confirmRejectTitle', 'confirmRejectBody', 'confirmYes', 'confirmNo'])
    assert.match(table, new RegExp(`\\n    ${key}: `), key);
for (const table of tables) assert.match(table.match(/confirmApproveBody: (.*)/)[1], /\{patient\}/);
// A guard that refuses on Confirm closes the modal, so its message is not hidden behind it.
const act = tsx.slice(tsx.indexOf('async function act('));
assert.ok(act.indexOf('if (confirmed) setConfirming(null);') > 0 && act.indexOf('if (confirmed) setConfirming(null);') < act.indexOf('setMessage('), 'confirm closes the modal before any guard');
console.log('plan-decision ok');
