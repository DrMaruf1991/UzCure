/* v2 PL-8: AN UNDATED PLAN STARTS ON ITS APPROVAL DATE.
   The engine serves `start_date_default` ({rule: "approval_date", date,
   editable}) on every read of an undated plan (routes._clinical_result_view,
   approval_use_case.start_date_default) and writes that date at approval. The
   screen dropped the field, printed "Not scheduled", demanded a start date
   before approval, and the decision gate refused to offer approval for a plan
   v2 accepts. Real components, four languages.
   Run: node scripts/test-start-date-default.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, root, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#overview', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('an undated plan states the approval date it will start on');

const undated = (withDefault) => ({
  ...fixtures.PLAN_RESULT,
  plan_metadata: { ...fixtures.PLAN_RESULT.plan_metadata, start_date: '' },
  ...(withDefault ? { start_date_default: { rule: 'approval_date', date: '2026-10-05', editable: true } } : {}),
});
const render = (result) => renderToStaticMarkup(React.createElement(PlanWorkspace, { result, canEdit: true, jobId: 'job1', patientId: 42, revision: 0 }));

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  check(`${lang}: the served default date is stated, and no start date is demanded`, () => {
    assert.ok(words.planStartDateDefault, `${lang} planStartDateDefault`);
    if (lang !== 'en') assert.notEqual(words.planStartDateDefault, dictionaries.en.planStartDateDefault);
    /* plan-review/1.2.0 (UI-R9): the start date is an editable note, edited
       where it is on the overview, which states the served default. */
    const review = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/start_date_default.json').review);
    assert.ok(review.notes.some((note) => note.kind === 'start_date'), 'the server serves the start date as a note');
    PLAN_LOCATION.hash = '#overview';
    const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: undated(true), review, canEdit: true, jobId: 'job1', patientId: 42, revision: review.revision }));
    assert.match(html, /data-start-date-default="2026-10-05"/);
    /* The date is in the reader's language, never the raw ISO value. */
    const { formatDateTime } = loader.load('src/lib/i18n/datetime.ts');
    const day = formatDateTime(lang, '2026-10-05', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
    assert.ok(html.includes(html$(words.planStartDateDefault.replace('{date}', day))), day);
    assert.ok(!html.includes(html$(words.planStartDateRequired)), 'a start date was demanded that v2 does not require');
  });
  check(`${lang}: missing default without a server review does not invent an approval requirement`, () => {
    const html = render(undated(false));
    assert.ok(!html.includes(html$(words.planStartDateRequired)));
    assert.doesNotMatch(html, /data-start-date-default=/);
  });
}
state.lang = 'en';

/* Clinical readiness is now the revision-bound server review contract. The
   date presentation above must not recreate a separate approval rule. */
const gate = fs.readFileSync(path.join(root, 'src/components/doctor-plan-review-gate.tsx'), 'utf8');
check('the approval gate delegates date readiness to the server review contract', () => {
  assert.match(gate, /readPlanReview\(job\)/);
  assert.match(gate, /canSubmitPlanReview\(reviewState,/);
  assert.doesNotMatch(gate, /const startDateMissing|approve-blocked-start-date/);
});
finish();
