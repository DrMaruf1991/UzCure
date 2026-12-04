/* Patient 360 shows the patient's own note about an exercise under its name,
   as plain text, only when there is one.
   Run: node scripts/test-chart-patient-exercise-note.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8');
let failed = 0;
const check = (name, fn) => {
  try { fn(); console.log(`ok - ${name}`); } catch (error) { failed += 1; console.log(`not ok - ${name}\n  ${error.message}`); }
};

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: p360PatientNote is present`, () => {
    assert.ok(JSON.parse(read(`src/locales/${lang}.json`)).p360PatientNote);
  });
}
check('the execution type carries patient_notes', () => {
  assert.match(read('src/components/uz/patient360/data.ts'), /patient_notes\?: string \| null/);
});
check('the executions table renders the note as text, only when non-empty', () => {
  const src = read('src/components/uz/patient360/workspace-tabs.tsx');
  assert.match(src, /task\.patient_notes\?\.trim\(\)/);
  assert.match(src, /p360PatientNote/);
  assert.doesNotMatch(src, /dangerouslySetInnerHTML/);
});
process.exit(failed ? 1 : 0);
