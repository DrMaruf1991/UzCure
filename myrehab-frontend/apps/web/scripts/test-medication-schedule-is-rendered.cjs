/* THE OPERATIVE MEDICINE SCHEDULE IS RENDERED FROM THE STRUCTURED FIELDS (ASTRA-02, run 5).

   Astra run 5 (web dbd916a1 / engine 771f040): a doctor changed `duration` to
   "14 days" or `frequency` to "every other day" / "as needed" / "twice daily"
   (or `time` to "10:00" beside dose_times 08:00), ticked the confirmation and
   saved. The tick recorded an assertion, not agreement; readback held wording
   contradicting the schedule the engine executes.

   Asserts: the wording keys are not editable fields of the medication form;
   each of the five reproductions is refused by the form as edited provenance;
   the operative schedule is rendered deterministically from the structured
   fields in en, ru, uz, uz-Cyrl, never from prose; a row it cannot render is
   unresolved (refused on a changed row, flagged on display); a new medicine
   with empty wording is accepted; every new sentence exists in all 4 locales.
   Run: node scripts/test-medication-schedule-is-rendered.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');

const timing = createLoader().load('src/lib/medication-timing.ts');
const { check, finish } = runner('the operative medicine schedule is rendered from the structured fields');
const workspace = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
const start = workspace.indexOf('const medsEditor =');
const section = workspace.slice(start, workspace.indexOf('itemName:', start));
const render = workspace.slice(workspace.indexOf('renderItem:', start), workspace.indexOf('canEdit:', start));

const ONCE_DAILY_7 = { medication: 'SYNTHETIC', dose: 'documented', time: 'Morning', dose_times: ['08:00'], frequency: 'once daily', duration: '7 days', instructions: '', notes: '', doses_per_day: 1, interval_days: 1, weekdays: [], as_needed: false, course_days: 7, open_course: false };
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'];

check('the wording keys are not editable fields of the medication form', () => {
  const keys = [...section.matchAll(/\{ key: "([^"]+)"/g)].map((m) => m[1]);
  for (const key of ['time', 'frequency', 'duration']) assert.ok(!keys.includes(key), `${key} is still an editable field`);
  assert.ok(keys.includes('course_days') && keys.includes('interval_days'));
});

for (const change of [{ duration: '14 days' }, { frequency: 'every other day' }, { frequency: 'as needed' }, { frequency: 'twice daily' }, { time: '10:00' }]) {
  check(`ASTRA-02 run5 confirmed contradiction is refused as edited wording: ${JSON.stringify(change)}`, () => {
    assert.deepEqual([...timing.medicationWordingEdited(ONCE_DAILY_7, { ...ONCE_DAILY_7, ...change })], Object.keys(change));
  });
}

check('the form refuses edited wording and an unresolved schedule before saving', () => {
  assert.match(section, /medicationWordingEdited\(base, item\)/);
  assert.match(section, /medicationScheduleUnresolved\(item\)/);
});

check('the operative schedule is rendered from structured fields in all four languages', () => {
  const rendered = Object.fromEntries(LANGS.map((lang) => [lang, timing.renderMedicationSchedule(ONCE_DAILY_7, lang)]));
  assert.deepEqual(rendered, {
    en: 'every day, once a day, at 08:00, for 7 days',
    ru: 'ежедневно, 1 р. в день, в 08:00, в течение 7 дн.',
    uz: 'har kuni, kuniga 1 marta, soat 08:00 da, 7 kun davomida',
    'uz-Cyrl': 'ҳар куни, кунига 1 марта, соат 08:00 да, 7 кун давомида',
  });
  for (const lang of LANGS) {
    const fourteen = timing.renderMedicationSchedule({ ...ONCE_DAILY_7, course_days: 14 }, lang);
    assert.match(fourteen, /14/);
    assert.doesNotMatch(fourteen, /\b7\b/);
  }
});

check('the wording is never read: contradicting prose does not change the rendered schedule', () => {
  for (const lang of LANGS) {
    assert.equal(
      timing.renderMedicationSchedule({ ...ONCE_DAILY_7, frequency: 'twice daily', duration: '14 days', time: '10:00' }, lang),
      timing.renderMedicationSchedule(ONCE_DAILY_7, lang),
    );
  }
  assert.match(timing.renderMedicationSchedule({ ...ONCE_DAILY_7, interval_days: null, weekdays: [1, 3] }, 'en'), /^on Mon, Wed/);
  assert.match(timing.renderMedicationSchedule({ ...ONCE_DAILY_7, interval_days: null, as_needed: true }, 'en'), /^as needed/);
});

check('unknown is unresolved, never invented; non-canonical types are not read', () => {
  const unknown = { ...ONCE_DAILY_7, course_days: null, interval_days: null, doses_per_day: null, dose_times: [] };
  assert.deepEqual([...timing.medicationScheduleUnresolved(unknown)], ['interval_days', 'dose_times', 'course_days']);
  for (const lang of LANGS) assert.equal(timing.renderMedicationSchedule(unknown, lang), null);
  assert.equal(timing.renderMedicationSchedule({ ...ONCE_DAILY_7, course_days: '14' }, 'en'), null);
  assert.equal(timing.renderMedicationSchedule({ ...ONCE_DAILY_7, interval_days: '2' }, 'en'), null);
});

check('a new medicine with empty wording is not edited provenance', () => {
  assert.deepEqual([...timing.medicationWordingEdited(undefined, { ...ONCE_DAILY_7, time: '', frequency: '', duration: '' })], []);
});

check('the display shows the rendered schedule as operative and the wording only as provenance', () => {
  assert.match(render, /renderMedicationSchedule\(med, lang/);
  assert.match(render, /data-med-schedule="operative"/);
  assert.match(render, /data-med-schedule="unresolved"/);
  assert.match(render, /data-med-wording="provenance"/);
});

for (const lang of LANGS) {
  check(`${lang}: every new schedule sentence is worded`, () => {
    const dict = dictionaries[lang];
    for (const key of ['planMedWordingIsProvenance', 'planMedScheduleUnresolved', 'planMedScheduleNotStructured', 'planMedSourceWording', 'planMedScheduleReconcile']) {
      assert.ok(typeof dict[key] === 'string' && dict[key].trim(), `${lang} lacks ${key}`);
    }
  });
}

finish();
