/* Real gate rendering, pinned server fixtures. No network or browser process. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const ts = require('typescript');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root, html$ } = require('./support/tsx-harness.cjs');
const state = { lang: 'en', job: null, openEditors: 0, saving: false, readback: false, requestedLanguage: null, answeredLanguage: null };
let mutationRequests = 0;
let hook = 0, workspace;
/* This SSR test supplies named state, not hook ordinals. Derive the ordered
   declarations from the actual gate so adding an unrelated hook cannot turn
   editor counts into another state. Scoped drafts each own one state cell;
   the exact count assertion below fails if that boundary changes. */
const gateSource = ts.createSourceFile('doctor-plan-review-gate.tsx',
  fs.readFileSync(path.join(root, 'src/components/doctor-plan-review-gate.tsx'), 'utf8'),
  ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const gateFunction = gateSource.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === 'DoctorPlanReviewGate');
assert.ok(gateFunction?.body, 'real gate owner must exist');
const stateNames = [];
function stateDeclarations(node) {
  if (ts.isVariableDeclaration(node) && ts.isArrayBindingPattern(node.name)
    && node.initializer && ts.isCallExpression(node.initializer) && ts.isIdentifier(node.initializer.expression)) {
    const owner = node.initializer.expression.text;
    if (owner === 'useState' || owner === 'useReviewDecisionDraft') {
      const name = node.name.elements[0]?.name?.getText(gateSource);
      assert.ok(name, 'state cell has a semantic name');
      stateNames.push(owner === 'useReviewDecisionDraft' ? `${name}.draft` : name);
    }
  }
  ts.forEachChild(node, stateDeclarations);
}
stateDeclarations(gateFunction.body);
for (const name of ['state', 'job', 'openEditors', 'editSaving']) assert.equal(stateNames.filter(value => value === name).length, 1, name);
const domProps = (props, omitted) => Object.fromEntries(Object.entries(props).filter(([key]) => !omitted.includes(key)));
const button = props => React.createElement('button', domProps(props, ['children', 'size', 'variant']), props.children);
const loader = createLoader({
  react: { ...React, useState: initial => {
    const name = stateNames[hook++];
    assert.ok(name, 'unexpected state cell: update the named harness boundary');
    const supplied = { state: 'ready', job: state.job, readAsked: state.answeredLanguage, openEditors: state.openEditors, editSaving: state.saving };
    const value = Object.hasOwn(supplied, name) ? supplied[name] : initial;
    return React.useState(value);
  } },
  '@/lib/i18n': i18nOverride(state),
  '@/lib/api': { apiFetch: () => { mutationRequests++; return new Promise(() => {}); } },
  '@/components/uz/session': { useSession: () => ({ role: 'doctor', readOnly: false, userId: 7, clinicSlug: 'fixture', displayName: 'Fixture reviewer' }) },
  '@/lib/use-job-poll': { useJobPoll: () => ({ job: null }) },
  '@/lib/use-plan-revision-readback': { usePlanRevisionReadback: () => ({ pending: state.readback, state: state.readback ? 'failed' : 'idle', retry() {}, begin() {} }) },
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams({ job_id: 'fixture-test-job', ...(state.requestedLanguage === null ? {} : { presentation_language: state.requestedLanguage }) }) },
  'next/dynamic': { __esModule: true, default: () => props => { workspace = props; return React.createElement(React.Fragment, null, props.decisionPanel, props.decisionActions); } },
  'next/link': { __esModule: true, default: props => React.createElement('a', domProps(props, ['children', 'prefetch']), props.children) },
  '@/components/uz/align': { FancyButton: button, RiIcon: () => null },
  '@/components/uz/primitives': { Button: button },
}, { window: { location: { reload() {} } }, document: { getElementById: () => null } });
const { DoctorPlanReviewGate } = loader.load('src/components/doctor-plan-review-gate.tsx');
const { canSubmitPlanReview } = loader.load('src/lib/plan-review-decision.ts');
const { readPlanReview } = loader.load('src/lib/plan-review-contract.ts');
const { PLAN_REVIEW_GATE_COPY } = loader.load('src/lib/plan-review-gate-copy.ts');
const { planRefusalReasonText } = loader.load('src/lib/plan-refusal-copy.ts');
const { check, finish } = runner('server-authoritative review gate');
/* Server blockers no queue task carries: the ones the decision area names itself. */
const untasked = job => job.review.readiness.blockers.filter(blocker => !job.review.decision_queue.some(task => task.blocking_reason === blocker.reason));
const fixture = name => JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs', `${name}.json`), 'utf8'));
function render(job, workflow = {}) {
  Object.assign(state, { job, openEditors: 0, saving: false, readback: false, requestedLanguage: null, answeredLanguage: null }, workflow);
  hook = 0; workspace = undefined;
  const html = renderToStaticMarkup(React.createElement(DoctorPlanReviewGate));
  assert.equal(hook, stateNames.length, 'all actual state cells match the named gate declarations');
  assert.ok(workspace, 'gate must render the plan even if review is unavailable');
  return html;
}
const approveTag = html => html.match(/<button\b[^>]*data-bar-action="approve"[^>]*>/)?.[0];
function formIn(node, id) {
  if (!React.isValidElement(node)) return null;
  if (node.type === 'form' && node.props.id === id) return node;
  for (const child of React.Children.toArray(node.props.children)) {
    const found = formIn(child, id);
    if (found) return found;
  }
  return null;
}
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  check(`${lang}: approvable server revision opens decision despite contradictory legacy clinical fields`, () => {
    const job = fixture('approvable');
    Object.assign(job, { verdict: 'abstained', is_actionable: false, episode_status: 'closed' });
    job.result = { ...job.result, phases: [], safety_alerts: [{ finding_id: 'old-local-rule' }], findings: [{ finding_id: 'other-local-rule' }], plan_metadata: {} };
    const html = render(job);
    assert.ok(approveTag(html)); assert.doesNotMatch(approveTag(html), /disabled/);
    assert.equal(workspace.review, job.review); assert.equal(workspace.canEdit, true);
  });
  check(`${lang}: request-only requirements remain visible and can be submitted for server validation`, () => {
    for (const name of ['decisions_only', 'blocker_critical_ack_required']) {
      const job = fixture(name), html = render(job);
      assert.equal(job.review.readiness.approvable, false); assert.equal(job.review.readiness.ready_for_decision, true);
      assert.ok(approveTag(html)); assert.doesNotMatch(approveTag(html), /disabled/);
      assert.match(html, /data-approval-request-pending/); assert.doesNotMatch(html, /data-approve-ready/);
      assert.deepEqual(Array.from(workspace.decisionBlockers, item => item.reason), job.review.readiness.blockers.map(item => item.reason));
      if (name === 'blocker_critical_ack_required') assert.match(html, /id="critical-safety-acknowledgement"/);
    }
  });
  check(`${lang}: durable blockers preserve order, details and resolution and disable submission`, () => {
    const job = fixture('acute_review_open'), html = render(job);
    assert.match(approveTag(html), /disabled/);
    // The approval bar retains every authoritative blocker, including task-backed
    // reasons: a closed task drawer must not leave a disabled button unexplained.
    assert.deepEqual(Array.from(workspace.decisionBlockers, item => item.reason), job.review.readiness.blockers.map(item => item.reason));
    assert.deepEqual(Array.from(workspace.decisionBlockers, item => item.resolution), job.review.readiness.blockers.map(item => item.resolution));
    assert.deepEqual(Array.from(workspace.decisionBlockers, item => item.details), job.review.readiness.blockers.map(item => item.details));
    assert.deepEqual(Array.from(workspace.decisionBlockers, item => item.taskId), job.review.readiness.blockers.map(item => job.review.decision_queue.find(task => task.blocking_reason === item.reason)?.id));
    for (const blocker of untasked(job)) assert.ok(html.includes(html$(planRefusalReasonText(blocker.reason, lang))));
    /* A blocker the server raised a task for is drawn by that task (each fact once). */
    for (const blocker of job.review.readiness.blockers.filter(item => !untasked(job).includes(item))) assert.ok(job.review.decision_queue.some(task => task.blocking_reason === blocker.reason));
  });
  check(`${lang}: missing/unsupported/malformed/stale contract is explicitly read-only`, () => {
    for (const mutate of [job => delete job.review, job => { job.review.contract_version = 'plan-review/future'; }, job => { delete job.review.counts; }, job => { job.edit_count += 1; }]) {
      const job = fixture('approvable'); mutate(job);
      const html = render(job);
      assert.equal(workspace.canEdit, false); assert.equal(workspace.review, undefined);
      assert.equal(approveTag(html), undefined); assert.doesNotMatch(html, /data-bar-action="reject"/);
      assert.ok(html.includes(html$(PLAN_REVIEW_GATE_COPY[lang].unavailable)));
    }
  });
}
state.lang = 'en';
check('each unsaved/saving/readback workflow guard blocks a server-ready decision without mutating readiness', () => {
  for (const workflow of [{ openEditors: 1 }, { saving: true }, { readback: true }]) {
    const job = fixture('approvable'), original = JSON.stringify(job.review);
    const html = render(job, workflow);
    assert.match(approveTag(html), /disabled/); assert.equal(JSON.stringify(job.review), original);
  }
});
check('a pending presentation read retains the accepted language and closes its editors and actions', () => {
  const job = fixture('approvable'), before = JSON.stringify(job.review);
  const html = render(job, { requestedLanguage: 'ru', answeredLanguage: 'en' });
  assert.equal(workspace.requestedPresentationLanguage, 'en', 'no false refusal of the previous read');
  assert.equal(workspace.canEdit, false, 'the previous language is not the requested editable view');
  assert.match(approveTag(html), /disabled/);
  assert.match(html.match(/<button\b[^>]*data-bar-action="reject"[^>]*>/)?.[0] ?? '', /disabled/);
  assert.equal(JSON.stringify(job.review), before, 'pending transport never rewrites clinical readiness');
  assert.equal(workspace.decisionBlockers.some(row => row.id === 'approve-blocked-presentation-read'), true);
});
check('pending presentation handlers cannot send a decision even if submitted programmatically', () => {
  render(fixture('approvable'), { requestedLanguage: 'ru', answeredLanguage: 'en' });
  mutationRequests = 0;
  for (const id of ['plan-approve-form', 'plan-reject-form']) {
    const form = formIn(workspace.decisionPanel, id);
    assert.ok(form, id);
    form.props.onSubmit({ preventDefault() {} });
  }
  assert.equal(mutationRequests, 0);
});
check('the resolved requested read restores editors and approval', () => {
  const html = render(fixture('approvable'), { requestedLanguage: 'en', answeredLanguage: 'en' });
  assert.equal(workspace.canEdit, true);
  assert.doesNotMatch(approveTag(html), /disabled/);
  assert.equal(workspace.decisionBlockers.some(row => row.id === 'approve-blocked-presentation-read'), false);
});
check('accepted edit readback blocks language navigation without redefining read-only language choice', () => {
  render(fixture('approvable'), { readback: true });
  assert.equal(workspace.presentationSwitchDisabled, true);
  render(fixture('approvable'));
  assert.equal(workspace.presentationSwitchDisabled, false);
});
check('all pinned job fixtures follow the server boolean, never the number or severity of tasks', () => {
  const directory = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
  for (const file of fs.readdirSync(directory).filter(name => name.endsWith('.json'))) {
    const job = JSON.parse(fs.readFileSync(path.join(directory, file), 'utf8'));
    const review = readPlanReview(job); assert.equal(review.available, true, file);
    assert.equal(canSubmitPlanReview(review, { openEditors: 0, saving: false, readbackPending: false }), job.review.readiness.ready_for_decision, file);
  }
});

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  check(`${lang}: the refused view has one server-owned blocker, linked to its visible explanation`, () => {
    for (const name of ['presentation_not_ready_ru', 'presentation_not_ready_uz', 'presentation_not_ready_uz_cyrl']) {
      const job = fixture(name);
      const html = render(job);
      assert.equal(job.review.readiness.blockers.length, 1, name);
      assert.equal(workspace.decisionBlockers.length, 1, `${name}: a refused view must not become two approval blockers`);
      assert.equal(workspace.decisionBlockers[0].reason, 'PRESENTATION_NOT_READY', name);
      assert.equal(workspace.decisionBlockers[0].target, 'plan-not-ready-title', `${name}: the review queue is absent when the body is withheld`);
      assert.match(approveTag(html), /disabled/, name);
    }
  });
  check(`${lang}: a missing or different server presentation blocker keeps the local read defense`, () => {
    for (const serverLanguage of [null, 'uz', 'ru', 'doctor_review']) {
      const job = fixture('presentation_not_ready_ru');
      if (serverLanguage) {
        job.review.readiness.blockers[0].details.language = serverLanguage === 'doctor_review' ? 'ru' : serverLanguage;
        if (serverLanguage === 'doctor_review') job.review.readiness.blockers[0].details.scope = 'doctor_review';
        // A same-language server translation refusal does not explain a
        // contradictory read whose outer language invalidates its metadata.
        if (serverLanguage === 'ru') job.output_language = 'uz';
      }
      else {
        job.review.readiness.blockers = [];
        job.review.readiness.approvable = true;
        job.review.readiness.ready_for_decision = true;
      }
      const html = render(job);
      assert.ok(workspace.decisionBlockers.some(row => row.id === 'approve-blocked-presentation'));
      assert.match(approveTag(html), /disabled/);
    }
  });
}

for (const lang of ['en','ru','uz','uz-Cyrl']) {
  state.lang = lang;
  check(lang + ': editor guard uses locale plural categories for 1, 2, 5, 21', () => {
    const { dictionaries } = require('./support/tsx-harness.cjs');
    /* One counted message (lib/i18n/counted.ts, root CG): the category the language's rule picks. */
    const { pluralCategory } = loader.load('src/lib/i18n/counted.ts');
    for (const count of [1,2,5,21]) {
      const key = 'planApproveEditorsOpen.' + pluralCategory(lang, count);
      assert.equal(typeof dictionaries[lang][key], 'string', key);
      const expected = dictionaries[lang][key].replace('{n}', String(count));
      assert.ok(!expected.includes('(s)'));
      const html = render(fixture('approvable'), {openEditors:count});
      assert.ok(html.includes(html$(expected)), expected);
      assert.match(approveTag(html), /disabled/);
    }
  });
}
/* A rejected status does not certify a clinical rationale. Both real server
 * exchanges retain their full review/signature/patient binding; one POST was
 * exactly {}, the other explicitly recorded a reason. Compare independent
 * expected statements, not the component's own copy table. */
const rejectedTruth = {
  en: 'This plan was rejected and closed, so no decision is open here.',
  uz: 'Bu reja rad etilgan va yopilgan, shuning uchun bu yerda qaror ochiq emas.',
  ru: 'План отклонён и закрыт, поэтому здесь решение недоступно.',
  'uz-Cyrl': 'Бу режа рад этилган ва ёпилган, шунинг учун бу ерда қарор очиқ эмас.',
};
const closedCapture = name => JSON.parse(fs.readFileSync(path.join(root, 'e2e/fixtures/zero-phase-safety/v1', name), 'utf8'));
const optionalReason = closedCapture('empty-rejection-exchange.json');
const recordedReason = closedCapture('exchange.json');
assert.deepEqual(optionalReason.reject_request, {});
assert.equal(optionalReason.reject_response.body.rejection_reason, null);
assert.ok(recordedReason.reject_response.body.rejection_reason.length > 0);
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  check(`${lang}: rejected closure states only supported facts, with or without a recorded reason`, () => {
    for (const exchange of [optionalReason, recordedReason]) {
      const job = exchange.rejected_job, original = JSON.stringify(job);
      assert.equal(job.status, 'rejected');
      assert.equal(Object.hasOwn(job, 'rejection_reason'), false, 'GET contract does not certify a rationale');
      const html = render(job);
      const note = html.match(/<p\b[^>]*data-decision-note=""[^>]*>([\s\S]*?)<\/p>/)?.[1];
      assert.equal(note, html$(rejectedTruth[lang]));
      assert.equal(approveTag(html), undefined);
      assert.doesNotMatch(html, /data-bar-action="reject"/);
      assert.equal(JSON.stringify(job), original, 'rendering must not rewrite the closed record');
    }
  });
}
finish();
