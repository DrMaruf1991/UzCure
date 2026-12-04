const assert = require('node:assert/strict');
const React = require('react');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { checkAsync, finish } = runner('accepted edit readback quarantine');
const fixture = { ...require('../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_decided.json'), patient_id: 42 };
const cells = []; let cursor = 0; let requests = []; const confirmed = [];
const loader = createLoader({ react: { ...React,
  useState(initial) { const i = cursor++; if (!(i in cells)) cells[i] = initial; return [cells[i], value => { cells[i] = typeof value === 'function' ? value(cells[i]) : value; }]; },
  useRef(initial) { const i = cursor++; return cells[i] ??= { current: initial }; },
  useEffect(fn) { fn(); }, useCallback(fn) { return fn; },
}, '@/lib/api': { apiFetch: () => new Promise(resolve => requests.push(resolve)) } });
const { usePlanRevisionReadback } = loader.load('src/lib/use-plan-revision-readback.ts');
const { createPlanReviewReadSequence } = loader.load('src/lib/plan-review-read.ts');
const sequence = createPlanReviewReadSequence();
const callback = record => confirmed.push(record);
function render() { cursor = 0; return usePlanRevisionReadback(fixture.job_id, callback, sequence); }
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  await checkAsync('later generic reader cannot silently retire accepted edit when it supersedes readback', async () => {
    render().begin(fixture.edit_count, fixture.edit_count + 1, fixture.patient_id);
    assert.equal(render().pending, true);
    sequence.begin(); // later generic route read, possibly failed or too old
    requests.shift()({ ok: true, json: async () => ({ ...fixture, edit_count: fixture.edit_count + 1 }) });
    await tick();
    assert.equal(confirmed.length, 0);
    assert.equal(render().pending, true, 'accepted edit must remain quarantined until validated current readback');
    assert.equal(render().state, 'failed');
  });
  await checkAsync('retry is GET only and releases quarantine after a valid current record', async () => {
    const retry = render().retry();
    assert.equal(requests.length, 1);
    requests.shift()({ ok: true, json: async () => ({ ...fixture, edit_count: fixture.edit_count + 1 }) });
    await retry;
    assert.equal(confirmed.length, 1);
    assert.equal(render().pending, false);
  });
  for (const [name, response] of [
    ['failed refresh', { ok: false }],
    ['old revision', { ok: true, json: async () => fixture }],
    ['foreign patient', { ok: true, json: async () => ({ ...fixture, patient_id: 98765, edit_count: fixture.edit_count + 1 }) }],
    ['foreign job', { ok: true, json: async () => ({ ...fixture, job_id: 'foreign-synthetic', edit_count: fixture.edit_count + 1 }) }],
  ]) await checkAsync(`${name} cannot release an accepted edit`, async () => {
    render().begin(fixture.edit_count, fixture.edit_count + 1, fixture.patient_id);
    requests.shift()(response); await tick();
    assert.equal(render().pending, true); assert.equal(render().state, 'failed');
    assert.equal(confirmed.length, 1);
  });
  finish();
})();
