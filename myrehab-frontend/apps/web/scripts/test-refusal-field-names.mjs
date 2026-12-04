import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { createLoader } = createRequire(import.meta.url)('./support/tsx-harness.cjs');
const loader = createLoader();
const { refusalDetailLines } = loader.load('src/lib/plan-refusal-details.ts');
const { REFUSAL_DETAIL_COPY } = loader.load('src/lib/plan-refusal-copy.ts');

/* Every path the engine names in REQUIRED_SECTION_BLANK (approval_use_case._blank_required_leaves). */
const paths = ['phases.0.phase_name', 'phases.0.goal', 'phases.0.exercises', 'plan_metadata.diagnosis_short', 'safety_alerts', 'red_flags',
  'phases.0.exercises.0', 'phases.0.exercises.0.days_per_week'];
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const path of paths) {
    const [line] = refusalDetailLines({ paths: [path] }, lang);
    assert.ok(line, path);
    assert.ok(!line.includes(REFUSAL_DETAIL_COPY.unknownField[{ en: 0, ru: 1, uz: 2, 'uz-Cyrl': 3 }[lang]]), `${lang} ${path}: ${line}`);
  }
}
console.log('refusal field names ok');
