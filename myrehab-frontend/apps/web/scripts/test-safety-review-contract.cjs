const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root, html$ } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' }, buttons = [];
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  react: { ...React, useState: initial => React.useState(typeof initial === 'string' ? 'Synthetic review note' : initial) },
  '@/components/uz/primitives': { Button: props => {
    buttons.push(props);
    const rest = Object.fromEntries(Object.entries(props).filter(([key]) => !['children', 'variant', 'size'].includes(key)));
    return React.createElement('button', rest, props.children);
  } },
});
const components = loader.load('src/components/uz/plan-safety-review.tsx');
const { PLAN_REVIEW_QUEUE_COPY } = loader.load('src/lib/plan-review-queue-copy.ts');
const { check, checkAsync, finish } = runner('server-authoritative safety review panels');
const readFixture = name => JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs', `${name}.json`), 'utf8'));
const scenarios = [
  ['PlanSafetyReview', 'acute_review', 'acute_review_open', 'permit_activation', 'acute_review_decision'],
  ['DisclosureConfirm', 'disclosure', 'process_state_disclosure_unconfirmed', 'confirm', 'disclosures_confirmed'],
  ['SourcePreparationReview', 'source_preparation', 'process_state_source_preparation_unreviewed', 'record_review', 'source_preparation_reviewed'],
  /* plan-review/1.2.0: the self-check is not a review task (engine G-B); test-self-check-review.cjs. */
];
/* plan-review/1.2.0 (UI-R9): a disclosure or source-preparation record is a
   read-only note unless the server makes it a decision. The decision path is
   exercised by serving the same record as a decision. */
function asDecision(job, kind) {
  const queued = job.review.decision_queue.find(item => item.kind === kind);
  if (queued) return queued;
  const note = job.review.notes.find(item => item.kind === kind);
  job.review.notes = job.review.notes.filter(item => item !== note);
  job.review.decision_queue.push(note);
  return note;
}
function enrich(job, kind) {
  const meta = job.result.__meta ??= {};
  if (kind === 'acute_review') meta.artifact.safety_review.reason = 'Preserved synthetic clinical concern';
  if (kind === 'disclosure') meta.artifact.disclosure_provenance[0].text = 'Preserved synthetic disclosure sentence';
  if (kind === 'source_preparation') meta.safety.source_preparation_notices[0].detail = 'Preserved synthetic source preparation detail';
  return job;
}
function render(name, job, review = job.review, onConfirm = async () => false) {
  buttons.length = 0;
  return renderToStaticMarkup(React.createElement(components[name], { result: job.result, review, editable: true, busy: false, onConfirm, onDecide: onConfirm }));
}
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  for (const [name, kind, fixture, action] of scenarios) {
    check(`${lang} ${kind}: declared severity/state/actions override legacy result and unknown decision stays recorded`, () => {
      const job = enrich(readFixture(fixture), kind);
      const task = asDecision(job, kind);
      task.severity = 'none'; task.blocks_approval = false;
      task.current_decision = { future_record_kind: 'synthetic_record' }; task.allowed_actions = [];
      const html = render(name, job);
      assert.match(html, /data-alert-severity="none"/);
      assert.match(html, /data-safety-task-status="recorded"/);
      assert.ok(html.includes(html$(PLAN_REVIEW_QUEUE_COPY[lang].decisionRecorded)));
      assert.ok(html.includes(html$(PLAN_REVIEW_QUEUE_COPY[lang].doesNotBlock)));
      assert.equal(buttons.length, 0); assert.doesNotMatch(html, /<textarea/);
      task.current_decision = null; task.allowed_actions = [action]; task.severity = 'attention';
      const actionable = render(name, job);
      assert.match(actionable, /data-alert-severity="attention"/);
      assert.match(actionable, /data-safety-task-status="unrecorded"/);
      assert.equal(buttons.length, 1);
    });
    check(`${lang} ${kind}: absent contract or absent task keeps supplied clinical content, no implied pending decision or actions`, () => {
      const job = enrich(readFixture(fixture), kind);
      for (const review of [null, { ...job.review, decision_queue: [], notes: [] }]) {
        const html = render(name, job, review);
        assert.match(html, /data-safety-task-status="unavailable"/);
        assert.match(html, /data-alert-severity="unknown"/);
        assert.equal(buttons.length, 0); assert.doesNotMatch(html, /<textarea|data-safety-task-status="unrecorded"/);
        if (kind !== 'self_check') assert.match(html, /Preserved synthetic/);
        else assert.match(html, /phase_count_mismatch/);
      }
    });
  }
}
state.lang = 'en';
check('disclosure/source tasks with explicitly missing detail stay visible without inventing it', () => {
  for (const [name, kind, fixture] of scenarios.filter(row => ['disclosure', 'source_preparation'].includes(row[1]))) {
    const job = readFixture(fixture); asDecision(job, kind);
    if (name === 'SourcePreparationReview') {
      for (const notice of job.result.__meta.safety.source_preparation_notices) delete notice.detail;
    }
    const html = render(name, job);
    assert.match(html, /data-review-content-unavailable/);
    assert.match(html, /did not provide its clinical detail/);
    /* plan-review/1.2.0 (G-B): disclosure and source preparation are process
       states (gate editable_field / record), not decisions: the confirm or
       record-review control exists exactly when the server allows it. */
    const task = job.review.decision_queue.find(item => item.kind === (name === 'DisclosureConfirm' ? 'disclosure' : 'source_preparation'));
    /* A note (not a decision) is read-only: no control at all. */
    const allowed = task && task.allowed_actions.some(action => action === 'confirm' || action === 'record_review') ? 1 : 0;
    assert.equal(buttons.length, allowed, 'a control exists exactly when the server allows the action');
  }
});
check('a disclosure or source-preparation NOTE is read: content shown, no control (plan-review/1.2.0)', () => {
  for (const [name, kind, fixture] of scenarios.filter(row => ['disclosure', 'source_preparation'].includes(row[1]))) {
    const job = enrich(readFixture(fixture), kind);
    assert.ok(job.review.notes.some(item => item.kind === kind) && !job.review.decision_queue.some(item => item.kind === kind), `${kind} is a note`);
    const html = render(name, job);
    assert.match(html, /Preserved synthetic/);
    assert.equal(buttons.length, 0, `${kind}: a note offers no control`);
  }
});
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  for (const [name, kind, fixture] of scenarios.filter(row => ['disclosure', 'source_preparation'].includes(row[1]))) {
    check(`${lang} ${kind}: informational record has known status and never creates a decision`, () => {
      const job = enrich(readFixture(fixture), kind);
      const note = job.review.notes.find(item => item.kind === kind);
      assert.ok(note && !job.review.decision_queue.some(item => item.kind === kind));
      const html = render(name, job);
      assert.match(html, /data-safety-task-status="informational"/);
      assert.ok(html.includes(html$(PLAN_REVIEW_QUEUE_COPY[lang].gates[note.gate])));
      assert.ok(html.includes(html$(PLAN_REVIEW_QUEUE_COPY[lang].doesNotBlock)));
      assert.doesNotMatch(html, /data-safety-task-status="unavailable"|data-safety-task-status="unrecorded"/);
      assert.equal(buttons.length, 0);
      note.allowed_actions = ['confirm', 'record_review'];
      render(name, job);
      assert.equal(buttons.length, 0, 'notes cannot acquire decision controls');
    });
  }
}
state.lang = 'en';
check('supplied source-preparation detail remains visible from the authoritative fixture', () => {
  const job = readFixture('process_state_source_preparation_unreviewed');
  const detail = job.result.__meta.safety.source_preparation_notices[0].detail;
  assert.equal(typeof detail, 'string');
  assert.ok(detail.length > 0);
  const html = render('SourcePreparationReview', job);
  assert.ok(html.includes(detail));
  assert.doesNotMatch(html, /data-review-content-unavailable/);
});
check('disclosure text at a server target survives confirmation even without provenance.text', () => {
  const job = readFixture('process_state_disclosure_unconfirmed');
  job.result.plan_metadata.disclosures = ['Target-resolved synthetic disclosure'];
  job.result.__meta.disclosure_confirmation = { state: 'CONFIRMED' };
  const task = asDecision(job, 'disclosure');
  task.current_decision = { state: 'CONFIRMED' }; task.allowed_actions = []; task.blocks_approval = false;
  const html = render('DisclosureConfirm', job);
  assert.match(html, /Target-resolved synthetic disclosure/); assert.match(html, /data-safety-task-status="recorded"/);
  assert.doesNotMatch(html, /data-review-content-unavailable/); assert.equal(buttons.length, 0);
});
(async () => {
  for (const [name, , fixture, , flag] of scenarios) await checkAsync(`${name}: existing edit payload only, no fabricated server review metadata`, async () => {
    const job = readFixture(fixture), original = JSON.stringify(job.result.__meta);
    let submitted;
    render(name, job, job.review, async mutate => { submitted = structuredClone(job.result); mutate(submitted); return false; });
    const task = job.review.decision_queue[0];
    if (!task || !task.allowed_actions.some(action => action === 'confirm' || action === 'record_review' || action === 'permit_activation')) { assert.equal(buttons.length, 0, 'no control the server does not allow'); return; }
    assert.equal(buttons.length, 1);
    await buttons[0].onClick();
    assert.ok(submitted.plan_metadata[flag]);
    assert.equal(JSON.stringify(submitted.__meta), original);
  });
  finish();
})().catch(error => { console.error(error); process.exitCode = 1; });
