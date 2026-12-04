const assert = require('node:assert/strict');
const React = require('react');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('review decision draft ownership');
let state, pending;
const loader = createLoader({ react: { ...React,
  useState(initial) { state ??= typeof initial === 'function' ? initial() : initial; return [state, action => { pending = typeof action === 'function' ? action(state) : action; }]; },
  useCallback: fn => fn,
} });
const { reviewDecisionScope, useReviewDecisionDraft } = loader.load('src/lib/use-review-decision-draft.ts');
const { readPlanReview } = loader.load('src/lib/plan-review-contract.ts');
const { acceptPlanReviewRead, createPlanReviewReadSequence } = loader.load('src/lib/plan-review-read.ts');
const { queueFindingDispositions, queueTaskDecision } = loader.load('src/lib/plan-review-queue.ts');
const fixture = require('../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_decided.json');
const base = { ...structuredClone(fixture), job_id: 'synthetic-job-one', patient_id: 42 };
function render(job) {
  if (pending) { state = pending; pending = undefined; }
  return useReviewDecisionDraft(reviewDecisionScope(job), false);
}
function start() { state = pending = undefined; const [, set] = render(base); set(true); assert.equal(render(base)[0], true); return set; }
check('identical authoritative reads retain the pending answer without re-announcement', () => {
  start(); assert.equal(render(structuredClone(base))[0], true); assert.equal(pending, undefined);
});
for (const [name, mutate] of [
  ['different job', value => { value.job_id = 'synthetic-job-two'; }],
  ['different patient', value => { value.patient_id = 43; }],
  ['edit revision', value => { value.edit_count++; }],
  ['clinical payload without master', value => { delete value.result.__meta.presentation; value.result.plan_metadata.diagnosis_short = 'Changed synthetic subject'; }],
  ['new critical requirement', value => { value.review.readiness.blockers.push({ reason: 'CRITICAL_ACK_REQUIRED', details: {}, resolution: 'approval_request' }); }],
  ['lost critical requirement', value => { value.review.readiness.blockers = []; value.review.decision_queue = []; }],
  ['added finding', value => { value.review.decision_queue[0].finding_ids.push('new-subject'); }],
  ['removed finding', value => { value.review.decision_queue[0].finding_ids = []; }],
]) check(`${name} retires client acknowledgment in the same render`, () => {
  start(); const changed = structuredClone(base); mutate(changed);
  assert.notEqual(reviewDecisionScope(changed), reviewDecisionScope(base));
  assert.equal(render(changed)[0], false);
});
check('retired callback cannot resurrect a foreign document or restore an older revision', () => {
  const staleSetter = start(); const changed = { ...base, edit_count: base.edit_count + 1 };
  render(changed); render(changed); staleSetter(true);
  assert.equal(render(changed)[0], false);
  assert.equal(render(base)[0], false);
});
check('master changes retire local answers despite unchanged edit_count', () => {
  const make = master => ({ ...base, result: { ...base.result, __meta: { ...base.result.__meta, presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: master.repeat(64), presentation_revision: 'c'.repeat(64),
    requested_language: 'en', displayed_language: 'en', requested_state: 'READY', authority: 'generated', editable: true, available_languages: ['en'],
  } } } });
  state = pending = undefined; const [, set] = render(make('a')); set(true); assert.equal(render(make('a'))[0], true);
  assert.equal(render(make('b'))[0], false);
});
check('current durable per-finding decisions survive reorder and only current finding IDs are projected', () => {
  const task = { ...base.review.decision_queue[0], revision: 5, finding_ids: ['a', 'b'],
    current_decision: { revision: 2, dispositions: { a: 'acknowledged', b: 'stopped', old: 'amended' } } };
  assert.deepEqual(Object.keys(queueFindingDispositions(task)), ['a', 'b']);
  assert.deepEqual(Object.keys(queueFindingDispositions({ ...task, finding_ids: ['b', 'a'] })), ['b', 'a']);
  assert.deepEqual(Object.keys(queueFindingDispositions({ ...task, finding_ids: ['a', 'new'] })), ['a']);
  assert.deepEqual(Object.keys(queueFindingDispositions({ ...task, current_decision: null })), []);
});
check('future and malformed record revisions remain unavailable', () => {
  for (const revision of [99, -1, 1.5, '1', null]) {
    const task = { ...base.review.decision_queue[0], revision: 5, current_decision: { revision, disposition: 'acknowledged' } };
    assert.deepEqual(Object.keys(queueFindingDispositions(task)), []);
    assert.equal(queueTaskDecision(task, 'en'), 'No decision recorded');
  }
});
check('parent review revision binding is still mandatory for durable records', () => {
  const stale = structuredClone(base); stale.edit_count++;
  assert.equal(readPlanReview(stale).available, false);
  assert.equal(readPlanReview({ ...base, review: null }).available, false);
});
check('out-of-order readback cannot replace a newer document or cross patient/job', () => {
  const latest = { ...base, edit_count: 3 };
  for (const incoming of [{ ...base, edit_count: 2 }, { ...latest, patient_id: 43 }, { ...latest, job_id: 'other' }, { ...latest, edit_count: undefined }]) {
    assert.equal(acceptPlanReviewRead(latest, incoming), latest);
  }
  const newer = { ...base, edit_count: 4 };
  assert.equal(acceptPlanReviewRead(latest, newer), newer);
});
check('an incomplete new server record cannot inherit prior review authority', () => {
  const next = { ...base, edit_count: base.edit_count + 1 }; delete next.review;
  const read = acceptPlanReviewRead(base, next);
  assert.equal(read, next); assert.equal(readPlanReview(read).available, false);
});
check('shared read sequence retires earlier reads even for equal edit revisions and opaque masters', () => {
  const sequence = createPlanReviewReadSequence();
  const oldPresentation = sequence.begin(), editReadback = sequence.begin();
  assert.equal(sequence.current(oldPresentation), false); assert.equal(sequence.current(editReadback), true);
  const laterPresentation = sequence.begin();
  assert.equal(sequence.current(editReadback), false); assert.equal(sequence.current(laterPresentation), true);
  // Identity hashes carry no ordering. A current same-edit master is admissible.
  const next = structuredClone(base); next.result.__meta.presentation = { master_revision: 'a'.repeat(64) };
  assert.equal(acceptPlanReviewRead(base, next), next);
});
finish();
