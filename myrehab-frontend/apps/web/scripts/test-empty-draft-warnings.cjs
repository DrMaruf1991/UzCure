/* An empty technical-stop draft (engine doctor_draft.empty_draft_body, served
   through worker._outcome_to_result) is not a plan: staging jobs 61560468 and
   bbc6df55 showed "additional content that this viewer does not recognize"
   (evidence_gaps, a GeneratedPlan field, was unclassified) and "no medication
   schedule ... no interaction check" beside "No plan was generated". Only the
   abstention is said. A genuinely unknown field on a real plan still warns.
   Real components, rendered in Node, every UI language.
   Run: node scripts/test-empty-draft-warnings.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#all', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { countUnrecognizedPlanFields } = loader.load('src/lib/plan-condition.ts');
const { check, finish } = runner('an empty technical-stop draft states no plan-content warnings');

/* The served shape: GeneratedPlan.to_api_dict() of the empty draft body plus
   the worker's top-level keys. */
const EMPTY_DRAFT = {
  verdict: 'technical_interruption', decision: 'caution', abstention_reason: 'Generation stopped for a technical reason.',
  output_language: 'en',
  plan_metadata: { patient_name: '', patient_id: '', diagnosis_short: '', start_date: null, post_discharge_cap_weeks: 0, post_discharge_note: '' },
  phases: [], medication_schedule: [], drug_interactions: [],
  diet_plan: { tailored_for: [], recommended_foods: [], foods_to_avoid: [], supplements: [], additional_recommendations: [] },
  safety_alerts: [], actions: {}, claim_provenance: [], reassessment: [], uncertainty: [], omitted_sections: [],
  case_facts: [], evidence_gaps: [], findings: [], goals: [], untranslated_terms: [],
  requires_doctor_review: true, is_actionable: false, escalation_level: 'escalated', escalation_reasons: [],
  ai_disclosure: { ai_generated: true, requires_clinician_review: true, editable: true, code: 'ai_generated_review_required' },
  __meta: {},
};
const render = (result) => renderToStaticMarkup(React.createElement(PlanWorkspace, { result, canEdit: false }));

check('every key the engine serves on an empty draft is classified', () => {
  assert.equal(countUnrecognizedPlanFields(EMPTY_DRAFT), 0);
});
check('evidence_gaps on a real plan is not unrecognized content', () => {
  assert.equal(countUnrecognizedPlanFields({ ...fixtures.PLAN_RESULT, evidence_gaps: [] }), 0);
});
check('a genuinely unknown field is still counted', () => {
  assert.equal(countUnrecognizedPlanFields({ ...fixtures.PLAN_RESULT, evidence_gaps: [], novel_section: { a: 1 } }), 1);
});

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const copy = dictionaries[lang];
  check(`${lang}: empty draft shows the abstention and no unrecognized-content or medication note`, () => {
    const html = render(EMPTY_DRAFT);
    assert.ok(html.includes('data-plan-abstention=""'), 'abstention alert is drawn');
    assert.ok(html.includes(html$(copy.planAbstained)), 'No plan was generated');
    assert.ok(!html.includes('data-plan-unrecognized-content'), 'no unrecognized-content warning');
    assert.ok(!html.includes('data-plan-zero-note'), 'no zero medication/interaction note');
    assert.ok(!html.includes(html$(copy.planZeroMedsInteractionsNotChecked)));
  });
  check(`${lang}: empty draft carrying an unknown field still shows no plan-content warning`, () => {
    assert.ok(!render({ ...EMPTY_DRAFT, novel_section: 1 }).includes('data-plan-unrecognized-content'));
  });
  check(`${lang}: a real plan with a genuinely unknown field still warns`, () => {
    const html = render({ ...fixtures.PLAN_RESULT, evidence_gaps: [], novel_section: { a: 1 } });
    assert.ok(html.includes('data-plan-unrecognized-content'));
    assert.ok(html.includes(html$(copy.planUnrecognizedContent)));
  });
  check(`${lang}: a real plan with only served fields does not warn`, () => {
    assert.ok(!render({ ...fixtures.PLAN_RESULT, evidence_gaps: [] }).includes('data-plan-unrecognized-content'));
  });
}

finish();
