/* THE GLANCE WHILE THE PLAN IS CHECKED (owner, 2026-10-25).
   The written plan lands about 40 s before verification ends; a doctor watching
   the progress screen gets "Plan at a glance" (phases, weeks, exercises, phase
   names) from the job read's `draft_glance` (engine draft_glance.py). Never the
   plan: it opens when the check is done. Names show only in the reader's own
   language, never as English on a Russian or Uzbek screen.
   Run: node scripts/test-draft-glance.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, root, runner } = require('./support/tsx-harness.cjs');

const loaded = createLoader().load('src/components/uz/draft-glance.ts');
/* The harness loads the module in its own realm: compare plain copies. */
const readDraftGlance = (value, lang) => JSON.parse(JSON.stringify(loaded.readDraftGlance(value, lang)));
const { check, finish } = runner('a watching doctor gets a glance while the plan is checked');
const progress = fs.readFileSync(path.join(root, 'src/components/uz/plan-generation-progress.tsx'), 'utf8');

const names = [
  { en: 'Safe transfers', ru: 'Безопасные перемещения', uz: 'Xavfsiz koʻchish', uz_cyrl: 'Хавфсиз кўчиш' },
  { en: 'Walking endurance', ru: 'Выносливость при ходьбе', uz: 'Yurish chidamliligi', uz_cyrl: 'Юриш чидамлилиги' },
];
const glance = { phases: 2, weeks: 6, exercises: 7, phase_names: names };

check('the server glance reads in the reader\'s language', () => {
  assert.deepEqual(readDraftGlance(glance, 'ru'), { phases: 2, weeks: 6, exercises: 7, names: ['Безопасные перемещения', 'Выносливость при ходьбе'] });
  assert.deepEqual(readDraftGlance(glance, 'uz-Cyrl').names, ['Хавфсиз кўчиш', 'Юриш чидамлилиги']);
  assert.deepEqual(readDraftGlance(glance, 'en').names, ['Safe transfers', 'Walking endurance']);
});
check('a phase without the reader\'s language shows no names rather than English', () => {
  const partial = { ...glance, phase_names: [names[0], { en: 'Walking endurance' }] };
  assert.deepEqual(readDraftGlance(partial, 'uz').names, []);
  assert.equal(readDraftGlance(partial, 'uz').phases, 2);
});
check('no glance, or one without phases, shows nothing', () => {
  for (const value of [null, undefined, {}, { phases: 0, exercises: 0 }, 'x']) assert.equal(readDraftGlance(value, 'en'), null);
});
check('weeks the server did not state stay unstated, never 0', () => {
  assert.equal(readDraftGlance({ ...glance, weeks: null }, 'en').weeks, null);
});
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: the glance title and its draft note are worded, and its counts reuse the plan's counted messages`, () => {
    const words = dictionaries[lang];
    for (const key of ['prog.glance.title', 'prog.glance.draft', 'planPhaseCountLower.other', 'planUnitWeeks.other', 'planExerciseCountLower.other']) assert.ok(words[key], key);
  });
}
check('the progress screen shows the glance only while the run is live', () => {
  assert.match(progress, /readDraftGlance\(job\?\.draft_glance, lang\)/);
  assert.match(progress, /\{running && glance \? \(\s*<section[^>]*data-progression-glance=""/);
});

finish();
