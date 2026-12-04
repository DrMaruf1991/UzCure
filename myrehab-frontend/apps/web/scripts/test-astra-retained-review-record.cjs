/* Backend projection captured by the offline review_binding/review_queue probe.
 * The current task revision proves projection freshness; recording revision is audit history. */
const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('authoritative retained review record');
const { queueTaskDecision } = createLoader().load('src/lib/plan-review-queue.ts');
const projected = { id: 'acute_review:safety_review', kind: 'acute_review', gate: 'safety_decision',
  code: 'ACUTE_ACTIVATION_REVIEW', severity: 'critical', outcome: null, blocks_approval: false,
  blocking_reason: null, targets: ['__meta.artifact.safety_review'], finding_ids: [],
  allowed_actions: ['permit_activation', 'reject'],
  current_decision: { decision: 'ACTIVATION_PERMITTED', revision: 1 }, revision: 2,
  details: { concerns: [], invalidated: [] } };
check('current backend task preserves an unchanged-subject decision recorded earlier', () => {
  assert.equal(queueTaskDecision(projected, 'en'), 'Activation permitted');
});
check('changed subject projected as null remains undecided', () => {
  assert.equal(queueTaskDecision({ ...projected, current_decision: null }, 'en'), 'No decision recorded');
});
finish();
