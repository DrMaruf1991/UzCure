/* A MEDICATION EDIT SAVES THE SCHEDULE THE DOCTOR SEES.

   THE DEFECT THIS GUARDS (independent audit ASTRA-02, 2026-10-09).
   medication_schedule[i].dose_times (24-hour HH:MM, at most six) is what the
   engine schedules reminders from; `time` is only a patient-readable label
   (rec-engine entities.MedicationScheduleEntry; plan_writer reads `time` only
   when dose_times is absent, and schedules nothing when dose_times disagrees
   with doses_per_day). The medication form edited `time` alone and copied the
   old dose_times forward: changing 08:00 to 10:00 saved reminders at 08:00.

   Drives the real editor conversions (plan-section-editor.tsx asValues /
   fromValues) with the medication fields declared in plan-workspace.tsx, and
   the real rule (lib/medication-timing.ts) the form's validate applies:
   - dose_times is an editable field of the form, shown and saved as typed;
   - the audit's case (time 08:00 -> 10:00, dose_times left at 08:00) is
     refused before saving, naming both values; changing both saves exactly
     what is shown;
   - a typed clock list that the engine would refuse (not HH:MM, more than six,
     repeated) is refused; a worded label is never compared with clocks;
   - a stated doses_per_day the clocks disagree with is refused (the engine
     would schedule nothing).
   Run: node scripts/test-medication-dose-times.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');

const loader = createLoader();
const { asValues, fromValues } = loader.load('src/components/uz/plan-section-editor.tsx');
const { clockListProblem, splitClockList, labelClocks, medicationTimingProblem } = loader.load('src/lib/medication-timing.ts');
const { check, finish } = runner('a medication edit saves the schedule the doctor sees');

/* The medication form's fields, as plan-workspace.tsx declares them. */
const workspace = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
const start = workspace.indexOf('const medsEditor =');
const section = workspace.slice(start, workspace.indexOf('blank: () => ({ medication:', start));
const fields = [...section.matchAll(/\{ key: "([^"]+)",[^\n]*kind: "([^"]+)"/g)].map((m) => ({ key: m[1], kind: m[2], label: m[1] }));
const validateSource = workspace.slice(start, workspace.indexOf('itemName:', start));

const before = { medication: 'SYNTHETIC_TEST_MEDICINE', dose: '5 mg', time: '08:00', dose_times: ['08:00'], frequency: 'once daily', duration: '7 days', instructions: '', notes: '', doses_per_day: 1 };
const edit = (row, change) => fromValues({ ...asValues(row, fields, false), ...change }, fields, row, false);

check('dose_times is an editable clock-list field of the medication form', () => {
  assert.ok(fields.some((f) => f.key === 'dose_times' && f.kind === 'clocks'), JSON.stringify(fields));
  // Since ASTRA-02 run 5 `time` is provenance, not an editable field.
  assert.ok(!fields.some((f) => f.key === 'time'));
});
check('the form validates every save with the engine timing rule', () => {
  /* (item, base): since ASTRA-R4-01 the rule applies to a changed schedule only,
     as the server's does (test-medication-schedule-authority.cjs). */
  assert.match(validateSource, /validate:\s*\(item, base\)\s*=>\s*\{[\s\S]*medicationTimingProblem\(\{ \.\.\.item, time: null \}\)/);
});
check('the form shows the saved dose_times as the doctor reads them', () => {
  assert.equal(asValues({ dose_times: ['08:00', '20:00'] }, fields, false).dose_times, '08:00, 20:00');
  assert.equal(asValues({ dose_times: null }, fields, false).dose_times, '');
});
check('ASTRA-02 run 5: the time wording cannot be changed by the form (provenance)', () => {
  const saved = edit(before, { time: '10:00' });
  assert.equal(saved.time, '08:00');
  assert.deepEqual([...saved.dose_times], ['08:00'], 'dose_times shown in the form is what would be saved');
});
check('changing the dose times saves exactly what is shown; the wording stays provenance', () => {
  const saved = edit(before, { dose_times: '10:00' });
  assert.equal(saved.time, '08:00');
  assert.deepEqual([...saved.dose_times], ['10:00']);
  assert.equal(medicationTimingProblem({ ...saved, time: null }), null);
});
check('a typed list replaces the old one; nothing is carried forward unseen', () => {
  const saved = edit({ ...before, doses_per_day: 2, time: 'morning and evening' }, { dose_times: '07:30, 19:30' });
  assert.deepEqual([...saved.dose_times], ['07:30', '19:30']);
  assert.equal(medicationTimingProblem(saved), null);
  assert.deepEqual([...edit({ ...before, time: '' , doses_per_day: null }, { dose_times: '' }).dose_times], []);
});
check('a clock list the engine would refuse is refused', () => {
  assert.equal(clockListProblem(splitClockList('8am')).code, 'format');
  assert.equal(clockListProblem(splitClockList('25:00')).code, 'format');
  assert.equal(clockListProblem(splitClockList('8:00')).code, 'format');
  assert.equal(clockListProblem(splitClockList('01:00,02:00,03:00,04:00,05:00,06:00,07:00')).code, 'too_many');
  assert.equal(clockListProblem(splitClockList('08:00; 08:00')).code, 'repeated');
  assert.equal(clockListProblem(splitClockList('08:00, 20:00')), null);
  assert.equal(clockListProblem([]), null);
});
check('a worded label is never compared with clocks; a clock label is read as the engine reads it', () => {
  assert.equal(labelClocks('Утром, после еды'), null);
  assert.equal(medicationTimingProblem({ ...before, time: 'Ertalab' }), null);
  assert.equal(labelClocks('8:00 am; at night'), null, 'a partly worded label is not a clock list');
  assert.deepEqual([...labelClocks('8:00 pm, 08:00')], ['08:00', '20:00']);
  assert.equal(medicationTimingProblem({ ...before, time: '8:00 am' }), null);
});
check('a stated daily count the clocks disagree with is refused (the engine would schedule nothing)', () => {
  const problem = medicationTimingProblem({ ...edit(before, { dose_times: '08:00, 20:00' }), time: null });
  assert.equal(problem.code, 'count_disagrees');
  assert.equal(problem.dosesPerDay, 1);
  assert.equal(medicationTimingProblem({ ...before, time: 'twice', dose_times: [], doses_per_day: 2 }), null, 'empty clocks: configured later, never refused');
});
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: every dose-time sentence is worded`, () => {
    /* planEditClockTooMany counts its limit: a counted message family (root CG). */
    for (const key of ['planMedDoseTimes', 'planMedDoseTimesHint', 'planEditClockFormat', 'planEditClockTooMany.one', 'planEditClockTooMany.other', 'planEditClockRepeated', 'planMedTimeDisagrees', 'planMedDoseCountDisagrees']) {
      assert.ok(dictionaries[lang][key], key);
    }
    assert.notEqual(dictionaries[lang].planMedDoseTimes, dictionaries[lang].planMedWhen, 'the two fields must not share a name');
  });
}
finish();
