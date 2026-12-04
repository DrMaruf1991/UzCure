import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const copySrc = readFileSync(new URL('../src/components/today/copy.ts', import.meta.url), 'utf8');
const blocks = [...copySrc.matchAll(/reasonLabels: \{([\s\S]*?)\}/g)].map(m => m[1]);
assert.equal(blocks.length, 4, 'one reasonLabels table per language');
for (const [i, block] of blocks.entries()) {
  for (const key of ['draft_incomplete', '"pending approval"']) assert.ok(block.includes(key), `language ${i} lacks ${key}`);
}
const source = readFileSync(new URL('../src/components/today/plan-reviews.tsx', import.meta.url), 'utf8');
assert.ok(!/\?\?\s*reasonKey/.test(source), 'a reason the table does not know never renders as its raw key');
console.log('today reason labels ok');
