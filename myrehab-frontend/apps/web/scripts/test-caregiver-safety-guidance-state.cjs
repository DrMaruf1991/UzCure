/* The caregiver red-flags page beside its live feed (owner decision 2026-10-08).
   The static emergency list, the static "message the care team if" list and the
   tel:103 button were hardcoded clinical red-flag content and are gone. No
   caregiver-scoped API returns clinician-recorded safety guidance
   (caregivers.py /my/alerts and caregiver_scope.py carry none), so the page
   states that explicitly instead of becoming empty or inventing content.
   Run: node scripts/test-caregiver-safety-guidance-state.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const code = (source) => source.replace(/\/\*[\s\S]*?\*\//g, '');
const EXPECTED = {
  en: 'No clinician-recorded safety guidance is available on this page.',
  ru: 'На этой странице нет рекомендаций по безопасности, записанных врачом.',
  uz: 'Bu sahifada shifokor yozib qoldirgan xavfsizlik tavsiyalari yoʻq.',
  'uz-Cyrl': 'Бу саҳифада шифокор ёзиб қолдирган хавфсизлик тавсиялари йўқ.',
};
let failed = 0;
const check = (name, fn) => {
  try { fn(); console.log(`ok - ${name}`); } catch (error) { failed += 1; console.log(`not ok - ${name}\n  ${error.message}`); }
};

const gate = code(read('src/components/caregiver-red-flags-gate.tsx'));
const list = code(read('src/components/uz/care-alert-list.tsx'));
const overview = code(read('src/components/caregiver-dashboard-gate.tsx'));
check('the red-flags page puts the explicit no-guidance state beside its feed', () => {
  assert.match(gate, /aside=\{<NoClinicianSafetyGuidance \/>\}/);
  assert.doesNotMatch(gate, /RedFlagGuide/);
});
check('the guidance card renders the cgRfNoGuidance sentence and nothing static', () => {
  assert.match(list, /export function NoClinicianSafetyGuidance\(\)/);
  assert.match(list, /data-safety-guidance="none-recorded"/);
  assert.match(list, /t\("cgRfNoGuidance", "No clinician-recorded safety guidance is available on this page\."\)/);
  assert.doesNotMatch(list, /cgRfEmg|cgRfWry|tel:/);
});
check('the caregiver overview has no dial button', () => {
  assert.doesNotMatch(overview, /tel:|callEmergency|EmergencyCard/);
});
for (const lang of Object.keys(EXPECTED)) {
  const dict = JSON.parse(read(`src/locales/${lang}.json`));
  check(`${lang}: the no-guidance sentence exists`, () => assert.equal(dict.cgRfNoGuidance, EXPECTED[lang]));
}
if (failed) { console.log(`\n${failed} failed`); process.exit(1); }
console.log('\nall passed');
