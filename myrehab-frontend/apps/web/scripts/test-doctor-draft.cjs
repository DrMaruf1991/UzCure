/* A v2 DOCTOR DRAFT IS WRITTEN BY THE DOCTOR, NOT CLOSED.
   Migration to plan-review/1.0.0: the server's required-content task replaces
   the client's inferred draft/closure checklist heading. Keep the actual
   Add phase capability and the difference from a non-draft abstention tested.
   NEVER-FAIL d34: an internal stop is delivered as an abstaining body with no
   phases and the escalation `generation_draft_awaiting_doctor`
   (rehab-generation-engine-v2 candidate_runner.py:556); an edit that gives it
   phases makes it the doctor's plan (approval_use_case
   ._record_a_plan_the_doctor_wrote). The screen said "Clinical closure
   required … cannot be activated" and hid the phases section — with its Add
   phase control — whenever a plan had no phase, so the draft could only be
   rejected. Real components, four languages.
   Run: node scripts/test-doctor-draft.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#rehab', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('a doctor draft is offered for writing, not for closure');
const { PLAN_REVIEW_QUEUE_COPY } = loader.load('src/lib/plan-review-queue-copy.ts');
const contract = require('../contracts/plan-review/1.2.0/fixtures/jobs/blocker_draft_has_no_plan.json').review;

/* The served shape of a draft (candidate_runner._draft_generation_outcome). */
const draft = {
  ...fixtures.PLAN_RESULT,
  verdict: 'insufficient_information',
  decision: 'insufficient_information',
  abstention_reason: 'Verification could not confirm enough of the drafted plan.',
  phases: [],
  is_actionable: false,
  escalation_level: 'escalated',
  escalation_reasons: [{ code: 'generation_draft_awaiting_doctor', count: 1, alert_severity: 'critical' }],
  findings: [{ finding_id: 'd1', code: 'GENERATION_DRAFT_VERIFICATION_INCOMPLETE', detail: 'x', detail_language: 'en' }],
};
/* An abstention that is NOT a draft keeps the closure wording. */
const closure = { ...draft, escalation_reasons: [{ code: 'plan_withheld', verdict: 'contraindicated' }], verdict: 'contraindicated', findings: [] };
const render = (result, tab = 'rehab') => { PLAN_LOCATION.hash = `#${tab}`; return renderToStaticMarkup(React.createElement(PlanWorkspace, {
  result, review: contract, canEdit: true, jobId: 'job1', patientId: 42, revision: 0, escalationCodes: result.escalation_reasons,
})); };

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  const html = render(draft);
  const tasks = render(draft, 'review');
  check(`${lang}: a draft shows the localized server content task, never a locally inferred closure`, () => {
    const title = PLAN_REVIEW_QUEUE_COPY[lang].kinds.required_content;
    assert.ok(title);
    if (lang !== 'en') assert.notEqual(title, PLAN_REVIEW_QUEUE_COPY.en.kinds.required_content);
    assert.match(tasks, /data-review-task-kind="required_content"/);
    assert.ok(tasks.includes(html$(title)));
    assert.ok(!tasks.includes(html$(words.planClosureRequired)) && !html.includes(html$(words.planClosureRequired)), 'closure wording on a draft');
  });
  /* OWNER RULE 2026-10-17 (Astra F9): a record with no plan draws no plan
     scaffold. The draft is still the doctor's to write: the record's own
     DRAFT_HAS_NO_PLAN task carries the one action into writing, and the phases
     section with its Add phase control is drawn once the doctor takes it
     (e2e/plan-screen-truth-c22.spec.ts clicks it). */
  check(`${lang}: an editable draft offers writing from its own DRAFT_HAS_NO_PLAN task, not as a scaffold`, () => {
    assert.match(tasks, /data-plan-write-plan=""/);
    assert.doesNotMatch(html, /data-phase-actions-toolbar=""/);
    assert.doesNotMatch(html, /data-edit-add="phases"/);
    assert.doesNotMatch(html, /data-plan-edit-diagnosis=""/);
    assert.doesNotMatch(html, /id="monitoring"/);
  });
  check(`${lang}: a non-draft abstention preserves its reason and does not offer draft authoring`, () => {
    const closed = render(closure);
    assert.ok(closed.includes(html$(closure.abstention_reason)), 'the stored reason is retained');
    assert.doesNotMatch(closed, /data-edit-add="phases"/);
    assert.doesNotMatch(render(closure, 'review'), /data-plan-write-plan=""/);
    assert.match(render(closure, 'review'), /data-review-task-kind="required_content"/, 'the server task remains authoritative');
  });
}
state.lang = 'en';
finish();
