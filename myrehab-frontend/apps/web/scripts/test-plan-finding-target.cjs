const assert = require('node:assert/strict');
const { createLoader, i18nOverride, runner, dictionaries } = require('./support/tsx-harness.cjs');
const loader = createLoader({ '@/lib/i18n': i18nOverride({ lang: 'en' }) });
const { resolvePlanFindingTarget: resolve, planItemAnchor, canonicalPlanPath } = loader.load('src/lib/plan-finding-target.ts');
const { findingLocation, blockerExtraTargets } = loader.load('src/components/uz/plan-review/model.ts');
const { check, finish } = runner('finding links identify the delivered item rather than an authored index');
const result = {
  phases: [{ exercises: [{ name: 'Surviving A' }, { name: 'Surviving B', contraindications: 'Synthetic restriction' }] }],
  medication_schedule: [{ medication: 'Synthetic A' }, { medication: 'Synthetic B' }],
  drug_interactions: [{ title: 'First' }, { title: 'Second' }],
  diet_plan: { recommended_foods: ['First food', 'Second food'], additional_recommendations: ['First note'] },
  safety_alerts: [{ alert: 'Recorded alert' }],
  case_facts: ['Source fact'], goals: [{ goal: 'Source goal' }],
};
const t = (key, fallback) => dictionaries.en[key] ?? fallback ?? key;

/* plan-review/1.2.0 (engine root 4.1): every path the screen receives (a
   queue target, a finding's `row.path` plus its field) is the row's CURRENT
   path, placed by the server; the resolver never shifts it (no withheld
   parameter exists). */
check('a path is the server-placed current path: resolved as given', () => {
  const target = resolve('phases.0.exercises.1.contraindications', result);
  assert.equal(target.itemPath, 'phases.0.exercises.1');
  assert.equal(target.anchorId, planItemAnchor('phases.0.exercises.1'));
  assert.equal(target.exact, true);
  assert.match(findingLocation(t, 'phases.0.exercises.1.contraindications').named, /Exercise 2/);
});
check('bracketed indices name the same current row', () => {
  const target = resolve('phases[0].exercises[1].reps', result);
  assert.equal(target.itemPath, 'phases.0.exercises.1');
  assert.match(findingLocation(t, 'phases[0].exercises[1].reps').named, /Phase 1 · Exercise 2/);
});
check('the resolver takes no withheld set: a medication path is the row on screen', () => {
  assert.equal(resolve.length, 2);
  assert.equal(resolve('medication_schedule.1.dose', result).itemPath, 'medication_schedule.1');
});
check('interactions open the medication parent but focus the exact interaction', () => {
  const target = resolve('drug_interactions.1.description', result);
  assert.equal(target.sectionId, 'interactions');
  assert.equal(target.primarySectionId, 'meds');
  assert.equal(target.itemPath, 'drug_interactions.1');
});
check('diet list items retain their own index and overview disclosure parent', () => {
  const target = resolve('diet_plan.recommended_foods[1]', result);
  assert.equal(target.sectionId, 'diet');
  assert.equal(target.primarySectionId, 'overview');
  assert.equal(target.itemPath, 'diet_plan.recommended_foods.1');
});
check('nested medication dose times belong to the medication row, not a fictitious inner row', () => {
  assert.equal(resolve('medication_schedule.1.dose_times.0', result).itemPath, 'medication_schedule.1');
});
check('drug label lookup numbering is never interpreted as medication numbering', () => {
  const target = resolve('drug_label:1', result);
  assert.equal(target.sourceOnly, true);
  assert.equal(target.sectionId, 'claims');
  assert.equal(target.itemPath, null);
  assert.equal(target.exact, false);
  assert.equal(findingLocation(t, 'drug_label:1').named, 'Evidence and sources');
});
check('out-of-bounds plan items are not offered as actionable links', () => {
  assert.equal(resolve('drug_interactions.9.description', result), null);
  assert.equal(resolve('phases.9.goal', result), null);
  assert.equal(resolve('phases.0.exercises.9.reps', result), null);
  assert.equal(resolve('diet_plan.recommended_foods.9', result), null);
});
check('assessment/source arrays and unknown/retired fields have no invented plan rows', () => {
  for (const path of ['facts.0.source_quote', 'statements.0', 'retired_section.0', 'contraindications.0']) {
    assert.equal(resolve(path, result), null);
  }
});
check('source paths cannot inject selectors, prototype access or ambiguous indices', () => {
  for (const path of ['phases[-1]', 'phases.01', 'phases[0]" onclick="x', 'constructor.prototype', 'phases..0']) {
    assert.equal(canonicalPlanPath(path), null);
    assert.equal(planItemAnchor(path), null);
  }
});
check('resolving does not change clinical content', () => {
  const before = JSON.stringify(result);
  resolve('phases.0.exercises.1.name', result);
  assert.equal(JSON.stringify(result), before);
});
check('moved review fields target their actual shared document locations', () => {
  const moved = { reassessment: ['Synthetic reassessment'], uncertainty: ['Synthetic uncertainty'] };
  assert.equal(resolve('reassessment.0', moved).sectionId, 'monitoring');
  assert.equal(resolve('uncertainty.0', moved).sectionId, 'plan-uncertainty');
  assert.equal(resolve('uncertainty.0', moved).anchorId, 'plan-uncertainty');
});
/* Staging audit 2026-10-27: one exercise blank in two fields (amount, cadence)
   is two paths but one place; the "Blocked by" list named it twice. A click
   goes to an anchor, except a header field, which is reached by its own path. */
const clickKey = (path) => (path.startsWith('plan_metadata.') ? path : resolve(path, bigger)?.anchorId ?? path);
const labelOf = (path) => findingLocation(t, path).named;
const bigger = { phases: [{ exercises: [{ name: 'A' }, { name: 'B' }, { name: 'C' }] }, { exercises: [{ name: 'D' }, { name: 'E' }, { name: 'F' }] }] };
check('blocker targets: fields of one exercise give no extra link, even to the main target', () => {
  const paths = ['phases.1.exercises.2.reps', 'phases.1.exercises.2.weekly_frequency', 'phases.0.exercises.0.reps', 'phases.0.exercises.1.weekly_frequency', 'phases.0.exercises.1.reps', 'phases.0.exercises.0.weekly_frequency'];
  const extras = blockerExtraTargets(paths, labelOf, clickKey);
  assert.deepEqual(extras.map((row) => row.target), [paths[2], paths[3]]);
  assert.deepEqual(extras.map((row) => row.label), ['Phase 1 · Exercise 1', 'Phase 1 · Exercise 2']);
});
check('blocker targets: distinct header fields all keep their links', () => {
  const paths = ['plan_metadata.total_duration_weeks', 'plan_metadata.start_date', 'plan_metadata.post_discharge_cap_weeks'];
  assert.deepEqual(blockerExtraTargets(paths, labelOf, clickKey).map((row) => row.target), paths.slice(1));
});
finish();
