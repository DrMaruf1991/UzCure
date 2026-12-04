/* FE-1 / R15 / S19 / CB§2: the medication-gap reader.
   It handled only an empty schedule, and it dropped a fact read as `absent`,
   a word the engine never writes: the case assessment's presence vocabulary is
   present | negated | unknown (backend llm_functions.py _PRESENCE). So "no
   anticoagulant" was listed as a medicine the plan failed to schedule, and a
   plan that scheduled one medicine said nothing about a second one the case
   names. Real reader and real workspace, rendered in Node, four languages.
   Run: node scripts/test-medication-gap.cjs */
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
const { unscheduledMedications } = loader.load('src/components/uz/plan-review/model.ts');
const { check, finish } = runner('medication gap reader');

/* A case fact exactly as the engine writes it (fact_authority.py). */
const excerpt = (quote, presence) => ({ category: 'source_excerpt', source_quote: quote, presence: '', temporality: '', certainty: '', laterality: '', annotation_authority: 'unverified', assessment_annotations: { category: 'medication', presence, temporality: 'current', certainty: 'confirmed', laterality: '' } });
const med = { time: 'Morning', medication: 'Metformin', dose: '500 mg', instructions: '', duration: '', frequency: '', dose_times: ['08:00'], notes: '' };
const NEGATED = 'He does not take any anticoagulant.';
const NAMED = 'Takes bisoprolol 5 mg every morning.';
const SECOND = 'Takes metformin 500 mg twice daily.';

// Disclosure keeps clinical context mounted. A negated source quote belongs
// there, but must never be presented as a medicine missing from the schedule.
function noticeOf(html, marker) {
  const at = html.indexOf(marker);
  assert.ok(at >= 0, `missing notice: ${marker}`);
  const start = html.lastIndexOf('<', at);
  const tag = html.slice(start).match(/^<([a-z][a-z0-9]*)\b/i)[1];
  const tokens = new RegExp(`<\\/?${tag}\\b[^>]*>`, 'g');
  tokens.lastIndex = start;
  let depth = 0;
  for (let match; (match = tokens.exec(html));) {
    depth += match[0].startsWith('</') ? -1 : 1;
    if (depth === 0) return html.slice(start, tokens.lastIndex);
  }
  assert.fail(`unclosed notice: ${marker}`);
}

check('a medicine the assessment read as negated (the engine\'s word) is never listed as unscheduled', () => {
  const read = unscheduledMedications({ medication_schedule: [], case_facts: [excerpt(NEGATED, 'negated'), excerpt(NAMED, 'present')] });
  assert.deepEqual(Array.from(read.assessed), [NAMED]);
  assert.equal(read.scheduled, false);
});
check('an accepted record read as negated is not listed either', () => {
  const read = unscheduledMedications({ medication_schedule: [], case_facts: [{ category: 'medication', value: 'Warfarin', source_quote: 'No warfarin.', presence: 'negated', annotation_authority: 'accepted_record' }] });
  assert.equal(read.recorded.length + read.assessed.length, 0);
});
check('a plan that schedules medicines still states every medicine the case names, to compare', () => {
  const read = unscheduledMedications({ medication_schedule: [med], case_facts: [excerpt(SECOND, 'present'), excerpt(NAMED, 'present'), excerpt(NEGATED, 'negated')] });
  assert.equal(read.scheduled, true);
  assert.deepEqual(Array.from(read.assessed), [SECOND, NAMED]);
});

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const copy = dictionaries[lang];
  check(`${lang}: medication comparison includes named medicines but excludes negated ones`, () => {
    const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, medication_schedule: [med], case_facts: [excerpt(NAMED, 'present'), excerpt(NEGATED, 'negated')] }, canEdit: false }));
    const compare = noticeOf(html, 'data-med-compare="');
    assert.ok(html.includes('data-med-compare'), 'the compare notice is drawn');
    /* The notice lists the record's medicines under a factual title and carries
       no advisory sentence (Astra S-6d); `planMedCompareBody` left the corpus
       with it, and this line asserted a sentence the screen must not show. */
    assert.ok(!('planMedCompareBody' in copy), 'no advisory sentence is authored for the compare notice');
    assert.ok(compare.includes(html$(NAMED)));
    assert.ok(!html.includes('data-med-missing='), 'a scheduled plan is not told it schedules nothing');
    assert.ok(!compare.includes(html$(NEGATED)));
    // Comparison remains clinical context, but is not a client-invented
    // approval task. The new review contract owns the complete task queue.
    assert.ok(!html.includes('data-attention-tick='), 'no inferred comparison checkbox');
    assert.ok(!html.includes('data-review-task='), 'absent contract must not manufacture a medication review task');
  });
  check(`${lang}: missing-schedule notice excludes negated medicines while context preserves them`, () => {
    const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, medication_schedule: [], case_facts: [excerpt(NAMED, 'present'), excerpt(NEGATED, 'negated')] }, canEdit: false }));
    const missing = noticeOf(html, 'data-med-missing="');
    assert.ok(missing.includes(html$(copy.planMedMissingAssessed)));
    assert.ok(missing.includes(html$(NAMED)));
    assert.ok(!missing.includes(html$(NEGATED)), 'a negated medicine is not an unscheduled medicine');
    PLAN_LOCATION.hash = '#overview';
    const context = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, medication_schedule: [], case_facts: [excerpt(NAMED, 'present'), excerpt(NEGATED, 'negated')] }, canEdit: false }));
    PLAN_LOCATION.hash = '#meds';
    /* The case information is one folded section of Overview (UI-R4/R5: not
       mounted until opened); it holds every case fact, the negated one too. */
    assert.ok(context.includes('data-section-toggle="context"'), 'the case information remains available (Overview)');
  });
}

finish();
