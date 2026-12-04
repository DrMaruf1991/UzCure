/* PL-6 / CB§12: an empty interaction list is not a checked negative.
   "This plan lists no drug interactions." read, on 4/4 plans, as if the
   interactions had been checked and none found. Nothing checks them: the plan's
   author lists what it lists (entities.py DrugInteraction, source ai_extension),
   and no rule engine exists by design. The screen now says that no interaction
   check was performed, in every language. Real components, rendered in Node.
   Run: node scripts/test-interactions-not-checked.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#meds', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('an empty interaction list is not a checked negative');
const render = (overrides, props = {}) => renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, ...overrides }, canEdit: false, ...props }));
const zeroNote = (html) => (/data-plan-zero-note="">([^<]*)</.exec(html) || [])[1];
const med = { time: 'Morning', medication: 'Metformin', dose: '500 mg', instructions: '', duration: '', frequency: '', dose_times: ['08:00'], notes: '' };

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const copy = dictionaries[lang];
  check(`${lang}: the not-checked sentences exist and differ from each other`, () => {
    assert.ok(copy.planDdiNotChecked && copy.planZeroMedsInteractionsNotChecked);
    assert.notEqual(copy.planDdiNotChecked, copy.planZeroMedsInteractionsNotChecked);
  });
  check(`${lang}: no schedule and no interactions — the note says no interaction check was performed`, () => {
    const html = render({ medication_schedule: [], drug_interactions: [] });
    assert.equal(zeroNote(html), html$(copy.planZeroMedsInteractionsNotChecked));
  });
  check(`${lang}: a schedule and no interactions — the note says the empty list is not an interaction check`, () => {
    const html = render({ medication_schedule: [med], drug_interactions: [] });
    assert.equal(zeroNote(html), html$(copy.planDdiNotChecked));
  });
  check(`${lang}: the editable empty interactions section says the same, never a bare "lists none"`, () => {
    const html = render({ medication_schedule: [med], drug_interactions: [] }, { canEdit: true, jobId: 'job1', revision: 0, review: require('../contracts/plan-review/1.2.0/fixtures/jobs/approvable.json').review });
    const section = html.slice(html.indexOf('data-plan-section="interactions"'));
    assert.ok(section.includes(html$(copy.planDdiNotChecked)), 'interactions section carries the not-checked sentence');
  });
}

finish();
