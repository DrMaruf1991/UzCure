import assert from 'node:assert/strict';
import { planFailureCopy, planFailureClass } from '../src/lib/plan-failures.ts';

for (const code of ['GENERATION_SPEND_CAP_REACHED', 'GENERATION_SPEND_CAP_REACHED:cost_usd']) {
  assert.equal(planFailureCopy(code)?.key, 'prog.failure.processingLimit');
  assert.equal(planFailureClass(null, code), 'validation');
}
assert.equal(planFailureCopy('UNKNOWN_NEW_CODE'), null);
assert.equal(planFailureClass(null, 'PROVIDER_TIMEOUT'), 'transient');
console.log('Budget refusal disclosure and adjacent failure classes pass.');
