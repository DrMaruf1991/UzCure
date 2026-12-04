/* ROOTS 4.4 AND T4 (engine next-c c0f3659, 11d99c7; plan-review/1.2.0), web lockstep.
   4.4: the same exercise in a later phase is a continuation: the row states
   the phase it continues and `change_from_previous_phase` in the plan's
   words, the first row names the phases that continue it, every row of one
   exercise shares its chain; an unexplained repeat reaches the doctor as
   finding PHASE_REPEAT_WITHOUT_PROGRESSION, worded in all four languages.
   T4: an acute concern whose quotation the source does not contain
   (`concern_citation: "unverified"`) is marked as such; the integrity code
   CONCERN_WITHOUT_WORDS is said in all four languages.
   Run: node scripts/test-continuation-and-concern.cjs (fails on e1498120). */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');

const LOCATION = { hash: '#rehab', pathname: '/', search: '' };
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { PLAN_RESULT } = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('one exercise across phases; an unverified concern is marked');

const base = structuredClone(PLAN_RESULT.phases[0].exercises[0]);
const result = structuredClone(PLAN_RESULT);
result.phases = [
  { ...PLAN_RESULT.phases[0], phase_name: 'Synthetic early phase', exercises: [{ ...base, name: 'Synthetic walk', occurrence_id: 'occ-a' }] },
  { ...PLAN_RESULT.phases[0], phase_name: 'Synthetic middle phase', exercises: [{ ...base, name: 'Synthetic walk', occurrence_id: 'occ-b', continues_occurrence: 'occ-a', change_from_previous_phase: 'Synthetic longer distance with less support' }] },
  { ...PLAN_RESULT.phases[0], phase_name: 'Synthetic late phase', exercises: [{ ...base, name: 'Synthetic walk', occurrence_id: 'occ-c', continues_occurrence: 'occ-b', change_from_previous_phase: '' }] },
];
result.plan_metadata = { ...result.plan_metadata, total_duration_weeks: 6 };
result.findings = [{ finding_id: 'repeat-1', code: 'PHASE_REPEAT_WITHOUT_PROGRESSION', message_key: 'finding.PHASE_REPEAT_WITHOUT_PROGRESSION', claim_path: 'phases.2.exercises.0', row: { occurrence_id: 'occ-c', path: 'phases.2.exercises.0', delivered: true }, detail: 'Synthetic repeat detail', subject: 'Synthetic walk' }];
result.__meta = { ...result.__meta, artifact: { ...(result.__meta.artifact || {}), safety_review: {
  state: 'ACUTE_ACTIVATION_REVIEW', reason: 'Synthetic reason', integrity_codes: ['CONCERN_WITHOUT_WORDS'],
  concerns: [
    { rule_id: 'synthetic_a', state: 'PRESENT', currency: 'CURRENT_UNRESOLVED', concern: 'Synthetic concern kept in its words', concern_citation: 'unverified', supporting_evidence: [{ source_id: 'case', source_quote: 'Synthetic verified quote' }] },
    { rule_id: 'synthetic_b', state: 'PRESENT', currency: 'CURRENT_UNRESOLVED', concern: '', concern_citation: '', supporting_evidence: [] },
  ],
} } };
const review = structuredClone(JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json'), 'utf8')).review);
review.notes = [{ id: 'finding_group:PHASE_REPEAT_WITHOUT_PROGRESSION', kind: 'finding_group', gate: 'editable_field', code: 'PHASE_REPEAT_WITHOUT_PROGRESSION', severity: 'attention', outcome: 'DOCTOR_ATTENTION', blocks_approval: false, blocking_reason: null, targets: ['phases.2.exercises.0'], finding_ids: ['repeat-1'], allowed_actions: [], current_decision: null, revision: review.revision, details: {} }];

const draw = (tab) => { LOCATION.hash = `#${tab}`; return renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review, revision: review.revision, canEdit: false, documentLangCode: 'en' })); };
const say = (lang, key) => html$(dictionaries[lang][key]);

check('the server link (continues_occurrence) makes one progression: each row names the phase it continues and what changes', () => {
  const { exerciseContinuations } = loader.load('src/components/uz/plan-review/model.ts');
  assert.equal(typeof exerciseContinuations, 'function', 'exerciseContinuations exists');
  const raw = exerciseContinuations(result.phases, (index) => result.phases[index].phase_name);
  /* Values from the module's own realm: compared as data. */
  const map = new Map([...raw.entries()].map(([key, value]) => [key, JSON.parse(JSON.stringify(value))]));
  assert.deepEqual(map.get('phases.0.exercises.0'), { later: ['Synthetic middle phase'], chain: 'occ-a' });
  assert.deepEqual(map.get('phases.1.exercises.0'), { from: { phase: 'Synthetic early phase', change: 'Synthetic longer distance with less support' }, later: ['Synthetic late phase'], chain: 'occ-a' });
  assert.deepEqual(map.get('phases.2.exercises.0'), { from: { phase: 'Synthetic middle phase', change: '' }, later: [], chain: 'occ-a' });
});
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: the row states its continuation in the reader's language and the change in the plan's words`, () => {
    state.lang = lang;
    const { ExerciseRow } = loader.load('src/components/uz/plan-review/exercise-row.tsx');
    const row = (exercise, continuation) => renderToStaticMarkup(React.createElement('table', null, React.createElement('tbody', null,
      React.createElement(ExerciseRow, { exercise, path: 'phases.1.exercises.0', continuation }))));
    const changed = row(result.phases[1].exercises[0], { from: { phase: 'Synthetic early phase', change: 'Synthetic longer distance with less support' }, later: [], chain: 'occ-a' });
    assert.ok(changed.includes(html$(dictionaries[lang].planExContinuesFrom.replace('{phase}', 'Synthetic early phase'))), 'continues-from line');
    assert.ok(changed.includes(html$(dictionaries[lang].planExChangeFromPrevious)), 'change label');
    assert.match(changed, /Synthetic longer distance with less support/);
    const unchanged = row(result.phases[2].exercises[0], { from: { phase: 'Synthetic middle phase', change: '' }, later: [], chain: 'occ-a' });
    assert.ok(unchanged.includes(html$(dictionaries[lang].planExNoChangeStated)), 'no change stated');
    assert.ok(dictionaries[lang]['finding.PHASE_REPEAT_WITHOUT_PROGRESSION'], 'repeat finding worded');
    assert.ok(dictionaries[lang]['finding.CONCERN_WITHOUT_WORDS'], 'concern finding worded');
  });
}
state.lang = 'en';
check('the workspace draws the first row of a progression with the phases that continue it', () => {
  const html = draw('rehab');
  assert.match(html, /data-exercise-chain="occ-a"[^>]*data-exercise-continuation="first"|data-exercise-continuation="first"[^>]*data-exercise-chain="occ-a"/);
  assert.match(html, /Continues in a later phase: Synthetic middle phase/);
});
check('T4: an unverified concern is marked, a concern without words is named', () => {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    const html = draw('review');
    assert.match(html, /data-concern-citation="unverified"/, `${lang}: unverified mark`);
    assert.ok(html.includes(say(lang, 'planSafetyConcernUnverified')), `${lang}: unverified words`);
    assert.match(html, /data-acute-integrity-notice="concern-without-words"/, `${lang}: notice`);
    assert.ok(html.includes(say(lang, 'planAcuteConcernWithoutWords')), `${lang}: notice words`);
  }
  state.lang = 'en';
});
finish();
