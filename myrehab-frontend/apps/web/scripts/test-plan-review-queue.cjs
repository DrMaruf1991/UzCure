const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner, root } = require('./support/tsx-harness.cjs');
const loader = createLoader();
const { reviewQueuePresentation, queueTaskContext, queueTaskDecision, queueText, queueFindingDispositions } = loader.load('src/lib/plan-review-queue.ts');
const { PLAN_REVIEW_QUEUE_COPY: copy } = loader.load('src/lib/plan-review-queue-copy.ts');
const { check, finish } = runner('server-owned review queue presentation');
const folder = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
const fixtures = fs.readdirSync(folder).map(name => JSON.parse(fs.readFileSync(path.join(folder, name))).review);
const task = fixtures.find(review => review.decision_queue.length).decision_queue[0];
check('all pinned fixtures (33 or more) retain original counts, row order and task identity', () => {
  assert.ok(fixtures.length >= 33, String(fixtures.length));
  for (const review of fixtures) {
    const view = reviewQueuePresentation(review, 'en');
    assert.equal(view.counts, review.counts);
    assert.equal(view.rows.length, review.decision_queue.length);
    view.rows.forEach((row, index) => assert.equal(row.task, review.decision_queue[index]));
  }
});
check('client neither sorts severity nor reconciles counts against queue decisions', () => {
  const review = structuredClone(fixtures.find(value => value.decision_queue.length > 1));
  review.counts.total = 77; review.counts.decided = 33; review.counts.blocking = 55;
  review.decision_queue[0].severity = 'none'; review.decision_queue[0].blocks_approval = false;
  review.decision_queue[1].severity = 'critical'; review.decision_queue[1].blocks_approval = true;
  const view = reviewQueuePresentation(review, 'en');
  assert.equal(view.counts.total, 77); assert.equal(view.counts.decided, 33); assert.equal(view.counts.blocking, 55);
  assert.equal(view.rows[0].severity, copy.en.severity.none);
  assert.equal(view.rows[0].blocking, copy.en.doesNotBlock);
  assert.equal(view.rows[1].blocking, copy.en.blocks);
});
check('actual phase/exercise positions and known sections are localized without path leakage', () => {
  const sample = { ...task, targets: ['phases.1.exercises.2.reps', 'drug_interactions.0', 'diet_plan.recommended_foods.0'] };
  assert.equal(queueTaskContext(sample, 'en'), 'Phase 2 · Exercise 3 · Medicine interactions · Nutrition');
  assert.equal(queueTaskContext(sample, 'ru'), 'Фаза 2 · Упражнение 3 · Взаимодействия лекарств · Питание');
  assert.equal(queueTaskContext({ ...sample, targets: ['phases[1].exercises[2].sets'] }, 'en'), 'Phase 2 · Exercise 3');
});
check('unknown or unsafe target paths produce no fabricated item position or raw diagnostic', () => {
  assert.equal(queueTaskContext({ ...task, targets: ['UNKNOWN_ENGLISH_DIAGNOSTIC', '__proto__'] }, 'ru'), copy.ru.contextFallback);
  assert.equal(queueTaskContext({ ...task, targets: ['phases.9999999999999999999999.exercises.1'] }, 'en'), copy.en.sections.phases);
  assert.equal(queueTaskContext({ ...task, targets: [] }, 'uz'), copy.uz.contextFallback);
});
check('recorded decision is distinct from missing decision, including empty recorded JSON', () => {
  assert.equal(queueTaskDecision({ ...task, current_decision: null }, 'en'), copy.en.noDecision);
  assert.equal(queueTaskDecision({ ...task, current_decision: {} }, 'en'), copy.en.decisionRecorded);
  assert.equal(queueTaskDecision({ ...task, current_decision: { decision: 'ACTIVATION_PERMITTED' } }, 'ru'), copy.ru.decisions.ACTIVATION_PERMITTED);
  assert.equal(queueTaskDecision({ ...task, current_decision: { disposition: 'amended' } }, 'uz'), copy.uz.decisions.amended);
});
check('English server reasons, details, notes and unknown decisions do not become labels', () => {
  const sample = { ...task, code: 'RAW_CODE', details: { message: 'RAW_ENGLISH_DETAIL' }, current_decision: { decision: 'RAW_DECISION', note: 'RAW_CLINICAL_NOTE' }, targets: ['RAW_PATH'] };
  const review = { ...fixtures[0], decision_queue: [sample] };
  const { title, context, severity, blocking, decision } = reviewQueuePresentation(review, 'ru').rows[0];
  assert.ok(![title, context, severity, blocking, decision].join(' ').includes('RAW_'));
});
check('every supplied task kind/severity has localized copy in all four languages', () => {
  /* The pinned contract's own kinds (plan-review/1.2.0 has no self_check). */
  const expectedKinds = JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/plan-review.schema.json'), 'utf8')).$defs.DecisionItem.properties.kind.enum;
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    assert.deepEqual(Object.keys(copy[lang].kinds), expectedKinds);
    for (const kind of expectedKinds) {
      assert.ok(copy[lang].kinds[kind]);
      if (lang !== 'en') assert.notEqual(copy[lang].kinds[kind], copy.en.kinds[kind]);
    }
    for (const key of ['progress', 'unavailable', 'blockingTasks', 'pendingRequest']) assert.ok(copy[lang][key]);
  }
  assert.equal(copy.uz_cyrl, copy['uz-Cyrl']);
});
check('bar copy interpolates exact recorded server values without arithmetic', () => {
  assert.equal(queueText(copy.en.progress, { decided: 7, total: 99 }), 'Recorded decisions: 7/99');
  assert.equal(queueText(copy.en.blockingTasks, { n: 23 }), 'Approval-blocking tasks: 23');
});
check('presentation does not modify any supplied server review', () => {
  const before = JSON.stringify(fixtures);
  for (const review of fixtures) for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) reviewQueuePresentation(review, lang);
  assert.equal(JSON.stringify(fixtures), before);
});
check('server invalidation returns its task to review with localized notice in every language', () => {
  const review = JSON.parse(fs.readFileSync(path.join(folder, 'acute_review_invalidated.json'))).review;
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    const view = reviewQueuePresentation(review, lang);
    assert.equal(view.rows[0].invalidation, copy[lang].invalidated);
    assert.equal(view.rows[0].decision, copy[lang].noDecision);
    // The current server no longer turns ordinary plan safety prose into an
    // additional alarm task. Test the unaffected-row invariant explicitly.
    const unaffected = JSON.parse(fs.readFileSync(path.join(folder, 'decisions_only.json'))).review;
    const finding = unaffected.decision_queue.find(task => task.kind === 'finding_group');
    assert.ok(finding, 'the independent finding task must exist');
    assert.equal(reviewQueuePresentation(unaffected, lang).rows.find(row => row.task.id === finding.id).invalidation, null);
    assert.equal(view.counts, review.counts);
    if (lang !== 'en') assert.notEqual(copy[lang].invalidated, copy.en.invalidated);
  }
});
check('invalidation history does not erase a newly recorded current decision', () => {
  const review = JSON.parse(fs.readFileSync(path.join(folder, 'acute_review_invalidated.json'))).review;
  review.decision_queue[0].current_decision = { decision: 'ACTIVATION_PERMITTED', revision: review.revision };
  const row = reviewQueuePresentation(review, 'en').rows[0];
  assert.equal(row.decision, copy.en.decisions.ACTIVATION_PERMITTED);
  assert.equal(row.invalidation, copy.en.invalidatedThenReviewed);
});
check('malformed or future invalidations do not fabricate a review state', () => {
  const review = structuredClone(fixtures.find(value => value.decision_queue.length));
  for (const invalidated of [null, {}, [], ['RAW_ENGLISH_REASON'], [{ revision: -1 }], [{ revision: 1.5 }], [{ revision: review.revision + 1 }]]) {
    review.decision_queue[0].details = { invalidated };
    assert.equal(reviewQueuePresentation(review, 'en').rows[0].invalidation, null);
  }
});
check('grouped current decisions preserve per-finding identity and reject missing, unknown and future entries', () => {
  const grouped = { ...task, kind: 'finding_group', revision: 2, finding_ids: ['first', 'second'], current_decision: { dispositions: { first: 'acknowledged', second: 'stopped', outsider: 'amended' } } };
  assert.deepEqual(JSON.parse(JSON.stringify(queueFindingDispositions(grouped))), { first: { disposition: 'acknowledged', note: '' }, second: { disposition: 'stopped', note: '' } });
  assert.equal(queueTaskDecision(grouped, 'en'), copy.en.decisionRecorded);
  grouped.current_decision = { dispositions: { first: 'acknowledged', second: 'UNKNOWN' } };
  assert.deepEqual(Object.keys(queueFindingDispositions(grouped)), ['first']);
  assert.equal(queueTaskDecision(grouped, 'en'), copy.en.decisionRecorded);
  grouped.current_decision = { dispositions: { first: 'acknowledged', second: 'acknowledged' }, revision: 1 };
  assert.deepEqual(Object.keys(queueFindingDispositions(grouped)), ['first', 'second']);
  grouped.current_decision.revision = 3;
  assert.deepEqual(Object.keys(queueFindingDispositions(grouped)), []);
  grouped.current_decision.revision = 2;
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) assert.equal(queueTaskDecision(grouped, lang), copy[lang].decisions.acknowledged);
});
check('future scalar decisions cannot label a task acknowledged or newly reviewed', () => {
  const stale = { ...task, revision: 2, details: { invalidated: [{ revision: 2 }] }, current_decision: { disposition: 'acknowledged', revision: 3 } };
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    assert.equal(queueTaskDecision(stale, lang), copy[lang].noDecision);
    const row = reviewQueuePresentation({ ...fixtures[0], decision_queue: [stale] }, lang).rows[0];
    assert.equal(row.invalidation, copy[lang].invalidated);
  }
});
finish();
