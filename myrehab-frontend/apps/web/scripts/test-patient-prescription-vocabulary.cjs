/* The patient reads a prescription's controlled values in their own language.

   THE DEFECT THIS GUARDS (workstream N, 2026-10-09). laterality, weight_bearing
   and assistance_level are controlled vocabularies the engine emits in English
   (entities.py: left|right|bilateral, NWB|PWB|WBAT|FWB,
   independent|supervised|assisted|dependent) and that the four presentations
   share unchanged (they are structured fields, not prose). The doctor's review
   translates them (plan-review/model.ts VALUE_LABELS); the patient's helper,
   lib/prescription.ts prescriptionOf(), printed them raw, so an Uzbek patient
   read "Tomon: left" and "Tayanch: PWB" on My plan, the patient preview and
   Today. Two tables for one vocabulary is how the second screen drifted.

   Asserts, in all four languages, for every value of every vocabulary the
   patient sees: prescriptionOf() shows the corpus label, never the raw code;
   and the doctor's attributeValueLabel() shows the same label (one table).
   A value outside the vocabulary is still shown as received (never hidden).
   Real modules via scripts/support/tsx-harness.cjs; no network, no build.
   Run: node scripts/test-patient-prescription-vocabulary.cjs */
const assert = require('node:assert/strict');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');

const loader = createLoader({}, {});
const { prescriptionOf } = loader.load('src/lib/prescription.ts');
const { attributeValueLabel, VALUE_LABELS } = loader.load('src/components/uz/plan-review/model.ts');
const { check, finish } = runner('patient prescription vocabulary');

const FIELDS = ['laterality', 'weight_bearing', 'assistance_level'];
for (const lang of Object.keys(dictionaries)) {
  const t = (key, fallback) => dictionaries[lang][key] ?? fallback ?? key;
  for (const field of FIELDS) {
    for (const [code, entry] of Object.entries(VALUE_LABELS[field])) {
      for (const sent of [code, code.toUpperCase()]) {
        check(`${lang}: ${field}=${sent} reads as the reader's label`, () => {
          const fact = prescriptionOf({ [field]: sent }, t, lang).setup.find((f) => f.field === field);
          assert.ok(fact, `${field} fact missing`);
          const expected = dictionaries[lang][entry.key];
          assert.ok(expected, `corpus key ${entry.key} missing in ${lang}`);
          assert.equal(fact.value, expected);
          assert.equal(attributeValueLabel(t, field, sent), expected, 'doctor and patient read one table');
          if (lang !== 'en') assert.notEqual(fact.value.toLowerCase(), code, 'the raw English code reached the patient');
        });
      }
    }
    check(`${lang}: an unknown ${field} value is shown as received, never hidden`, () => {
      const fact = prescriptionOf({ [field]: 'toe-touch only' }, t, lang).setup.find((f) => f.field === field);
      assert.equal(fact.value, 'toe-touch only');
    });
  }
}
/* The locked phase's server prose. GET /plans/my/current composes, for every
   locked phase, message "Unlocks after doctor review" in English
   (backend plans.py _phases_for_patient); patient-plan.tsx rendered it under
   the phase title in every language. The page states the lock with its own
   Locked badge and phaseProgression copy; it must not read the field again. */
const fs = require('node:fs');
check("patient plan never renders a phase's server-composed message", () => {
  const source = fs.readFileSync('src/components/uz/patient-plan.tsx', 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  assert.doesNotMatch(source, /\bitem\.message\b/);
  assert.doesNotMatch(source, /phases\?:\s*Array<\{[^}]*\bmessage\??:/);
});
finish();
