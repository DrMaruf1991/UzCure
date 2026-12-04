import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { phaseActions } from '../src/lib/phase-actions.ts';

assert.deepEqual(phaseActions(1, 2, 'active'), { advanceTo: 2, regressTo: null });
assert.deepEqual(phaseActions(2, 2, 'active'), { advanceTo: null, regressTo: 1 });
assert.deepEqual(phaseActions(2, 3, 'active'), { advanceTo: 3, regressTo: 1 });
assert.deepEqual(phaseActions(null, 2, 'active'), { advanceTo: null, regressTo: null });
assert.deepEqual(phaseActions(1, null, 'active'), { advanceTo: null, regressTo: null });
// The server moves phases only on an active plan (409 otherwise): no controls before it starts.
for (const status of ['delivered', 'approved', 'completed', null, undefined]) {
  assert.deepEqual(phaseActions(2, 3, status), { advanceTo: null, regressTo: null }, String(status));
}
assert.match(readFileSync(new URL('../src/components/uz/patient360/phase-controls.tsx', import.meta.url), 'utf8'), /phaseActions\(currentPhase, totalPhases, status\)/);

const keys = ['p360PhaseAdvance', 'p360PhaseRegress', 'p360PhaseRegressReason', 'p360PhaseConfirmAdvance', 'p360PhaseConfirmRegress', 'p360PhaseChanged', 'p360PhaseFailed'];
for (const locale of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  const messages = JSON.parse(readFileSync(new URL(`../src/locales/${locale}.json`, import.meta.url), 'utf8'));
  for (const key of keys) assert.ok(typeof messages[key] === 'string' && messages[key].trim(), `${locale} lacks ${key}`);
}
console.log('phase-actions ok');
