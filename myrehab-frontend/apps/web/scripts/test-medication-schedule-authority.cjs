/* A MEDICINE HAS ONE SCHEDULE: THE STRUCTURED FIELDS, RECONCILED BY THE DOCTOR.

   THE DEFECTS THIS GUARDS (independent audit, run 4, 2026-10-09, web 31700c3f).
   ASTRA-02: the medication form edited `frequency` and `duration` as wording and
   carried doses_per_day, interval_days, as_needed and course_days forward
   unseen. "7 days" -> "14 days", "once daily" -> "every other day", "as
   needed" or "twice daily" each saved a row the engine still scheduled as once
   daily for seven days, and nothing asked whether that was meant.
   ASTRA-R4-01: the form turned an absent dose_times into [] on an unrelated
   note edit, and the timing rule then refused the save (label_disagrees): a
   legacy medicine could not take a note.

   Asserts, against the real editor conversions (plan-section-editor.tsx), the
   medication fields plan-workspace.tsx declares, and the real rule
   (lib/medication-timing.ts):
   - every structured timing field is an editable field of the form, typed
     (whole numbers in the engine's bounds, a weekday choice, yes/no choices),
     and the form requires a reconciliation over exactly the engine's keys;
   - each of Astra's four reproductions is a schedule change the form will not
     save without the doctor's confirmation; the saved row carries the
     structured values the doctor set, and empty means "not stated" (null),
     never a value read out of the wording;
   - an untouched field keeps its stored value or its absence: the legacy
     time-only row takes a note with no schedule decision and no refusal; an
     untouched null and an untouched [] stay as they were;
   - structured fields the engine cannot schedule together are refused, only
     on a changed schedule (the server's own scope);
   - the confirmation reaches the server as plan_metadata.medication_timing_confirmed
     for exactly the saved row;
   - every new sentence, and both new server refusals, are worded in en, ru,
     uz and uz-Cyrl.
   Run: node scripts/test-medication-schedule-authority.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');

const loader = createLoader();
const editor = loader.load('src/components/uz/plan-section-editor.tsx');
const timing = loader.load('src/lib/medication-timing.ts');
const { check, finish } = runner('a medicine has one schedule: the structured fields, reconciled by the doctor');

const workspace = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
const start = workspace.indexOf('const medsEditor =');
const section = workspace.slice(start, workspace.indexOf('itemName:', start));
const fields = [...section.matchAll(/\{ key: "([^"]+)",[^\n]*?kind: "([^"]+)"([^\n]*)/g)].map((m) => {
  const integer = /integer: \{ min: (\d+), max: (\d+) \}/.exec(m[3]);
  return { key: m[1], kind: m[2], label: m[1], ...(integer ? { integer: { min: Number(integer[1]), max: Number(integer[2]) } } : {}) };
});
const ENGINE_STRUCTURED = ['dose_times', 'doses_per_day', 'interval_days', 'weekdays', 'as_needed', 'course_days', 'open_course'];
const ENGINE_SCHEDULE = ['medication', 'time', 'frequency', 'duration', ...ENGINE_STRUCTURED];

const ONCE_DAILY_7 = { medication: 'SYNTHETIC', dose: 'documented', time: '08:00', dose_times: ['08:00'], frequency: 'once daily', duration: '7 days', instructions: '', notes: '', doses_per_day: 1, interval_days: 1, weekdays: [], as_needed: false, course_days: 7, open_course: false };
const values = (row) => editor.asValues(row, fields, false);
const edit = (row, change) => editor.fromValues({ ...values(row), ...change }, fields, row, false);
const needsConfirmation = (row, change) => editor.reconciliationNeeded({ ...values(row), ...change }, row, fields, timing.MEDICATION_SCHEDULE_KEYS, false);
const has = (row, key) => Object.prototype.hasOwnProperty.call(row, key);
/* A legacy row: the 	ime clock, no dose_times key at all. */
const withoutDoseTimes = (row) => Object.fromEntries(Object.entries(row).filter(([key]) => key !== 'dose_times'));

check('every structured timing field is an editable, typed field of the medication form', () => {
  const byKey = Object.fromEntries(fields.map((f) => [f.key, f]));
  for (const key of ENGINE_STRUCTURED) assert.ok(byKey[key], `${key} is not editable: ${JSON.stringify(fields.map((f) => f.key))}`);
  assert.equal(byKey.dose_times.kind, 'clocks');
  assert.deepEqual(byKey.doses_per_day.integer, { min: 1, max: 12 });
  assert.deepEqual(byKey.interval_days.integer, { min: 1, max: 366 });
  assert.deepEqual(byKey.course_days.integer, { min: 1, max: 3650 });
  assert.equal(byKey.weekdays.kind, 'weekdays');
  assert.equal(byKey.as_needed.kind, 'boolean');
  assert.equal(byKey.open_course.kind, 'boolean');
});
check("the form's reconciliation covers exactly the engine's schedule keys", () => {
  assert.deepEqual([...timing.MEDICATION_SCHEDULE_KEYS], ENGINE_SCHEDULE);
  assert.match(section, /reconcile:\s*\{\s*keys: MEDICATION_SCHEDULE_KEYS/);
});

/* Since run 5 the wording is provenance and not a field of the form
   (test-medication-schedule-is-rendered.cjs); each reproduction is now the
   structured change the doctor makes instead. */
const REPRODUCTIONS = [
  ['course 7 -> 14 days', { course_days: '14' }],
  ['every other day', { interval_days: '2' }],
  ['as needed', { as_needed: 'true', interval_days: '' }],
  ['twice daily', { doses_per_day: '2', dose_times: '08:00, 20:00' }],
];
for (const [name, change] of REPRODUCTIONS) {
  check(`ASTRA-02 ${name}: a schedule change that is not saved without the doctor's confirmation`, () => {
    const saved = edit(ONCE_DAILY_7, change);
    assert.ok(timing.medicationScheduleChanged(ONCE_DAILY_7, saved));
    assert.equal(needsConfirmation(ONCE_DAILY_7, change), true);
  });
}
check('the doctor sets the structured values; the saved row carries exactly them', () => {
  const saved = edit(ONCE_DAILY_7, { course_days: '14', interval_days: '2', weekdays: '', as_needed: 'false' });
  assert.equal(saved.course_days, 14);
  assert.equal(saved.interval_days, 2);
  assert.equal(timing.medicationTimingProblem(saved), null);
  const prn = edit(ONCE_DAILY_7, { as_needed: 'true', interval_days: '', doses_per_day: '', dose_times: '' });
  assert.equal(prn.as_needed, true);
  assert.equal(prn.interval_days, null);
  assert.equal(prn.doses_per_day, null);
  assert.deepEqual([...prn.dose_times], []);
  assert.equal(timing.medicationTimingProblem({ ...prn, time: null }), null); // `time` is provenance (run 5)
  const weekly = edit(ONCE_DAILY_7, { interval_days: '', weekdays: '5,1,3' });
  assert.deepEqual([...weekly.weekdays], [1, 3, 5]);
});
check('unknown stays unknown: an emptied number is null (not stated), never read from the wording', () => {
  const saved = edit(ONCE_DAILY_7, { course_days: '' });
  assert.equal(saved.course_days, null);
  assert.equal(saved.duration, '7 days'); // provenance, untouched
});
check('whole numbers in the engine bounds only', () => {
  const byKey = Object.fromEntries(fields.map((f) => [f.key, f]));
  assert.equal(editor.integerProblem(byKey.doses_per_day, '1.5') !== null, true);
  assert.equal(editor.integerProblem(byKey.doses_per_day, '13') !== null, true);
  assert.equal(editor.integerProblem(byKey.doses_per_day, '0') !== null, true);
  assert.equal(editor.integerProblem(byKey.doses_per_day, '2'), null);
  assert.equal(editor.integerProblem(byKey.course_days, ''), null, 'empty: not stated');
});

check('ASTRA-R4-01: a legacy time-only medicine takes an unrelated note with no schedule decision', () => {
  const legacy = withoutDoseTimes(ONCE_DAILY_7);
  const saved = edit(legacy, { notes: 'Synthetic unrelated note' });
  assert.equal(has(saved, 'dose_times'), false, 'absent dose_times became a value');
  assert.equal(saved.notes, 'Synthetic unrelated note');
  assert.equal(timing.medicationScheduleChanged(legacy, saved), false);
  assert.equal(needsConfirmation(legacy, { notes: 'Synthetic unrelated note' }), false);
  assert.equal(timing.medicationTimingProblem(saved), null, 'absent dose_times reads the `time` clock: nothing disagrees');
});
check('untouched null, [] and absent structured fields stay exactly as stored', () => {
  const stored = { medication: 'SYNTHETIC', time: 'Morning', dose_times: [], frequency: '', duration: '', notes: '', doses_per_day: null };
  const saved = edit(stored, { notes: 'note' });
  assert.deepEqual([...saved.dose_times], []);
  assert.equal(saved.doses_per_day, null);
  for (const key of ['interval_days', 'weekdays', 'as_needed', 'course_days', 'open_course']) assert.equal(has(saved, key), false, key);
});
check('making an absent clock list empty IS a schedule change (absent reads `time`, [] reads nothing)', () => {
  const legacy = withoutDoseTimes(ONCE_DAILY_7);
  assert.equal(timing.medicationScheduleChanged(legacy, { ...legacy, dose_times: [] }), true);
  assert.equal(timing.medicationScheduleChanged(legacy, { ...legacy, dose_times: null }), true);
  assert.equal(timing.medicationScheduleChanged(legacy, { ...legacy }), false);
});
check('a new medicine is always reconciled', () => {
  assert.equal(editor.reconciliationNeeded(values({}), {}, fields, timing.MEDICATION_SCHEDULE_KEYS, true), true);
});

const CONTRADICTIONS = [
  [{ as_needed: 'true' }, 'interval_days'],
  [{ weekdays: '1,3' }, 'interval_days'],
  [{ open_course: 'true' }, 'course_days'],
  [{ as_needed: 'true', interval_days: '', weekdays: '2' }, 'weekdays'],
];
for (const [change, field] of CONTRADICTIONS) {
  check(`a changed schedule the engine cannot read is refused at ${field}: ${JSON.stringify(change)}`, () => {
    const problem = timing.medicationTimingProblem(edit(ONCE_DAILY_7, change));
    assert.ok(problem && problem.code === 'fields_contradict' && problem.field === field, JSON.stringify(problem));
  });
}
check('the form checks timing only when the schedule changed (the server scope)', () => {
  assert.match(section, /validate: \(item, base\) => \{\s*if \(!medicationScheduleChanged\(base, item\)\) return null;/);
});
check('the save sends the confirmation for exactly the saved row', () => {
  const save = workspace.slice(workspace.indexOf('save: (next, change) =>', start), workspace.indexOf('planLang:', start));
  assert.match(save, /if \(change\?\.reconciled\)/);
  assert.match(save, /metadata\[MEDICATION_TIMING_CONFIRMATION_FLAG\] = \[`medication_schedule\.\$\{change\.index\}`\]/);
  assert.equal(timing.MEDICATION_TIMING_CONFIRMATION_FLAG, 'medication_timing_confirmed');
  const editorSource = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-section-editor.tsx'), 'utf8');
  assert.match(editorSource, /if \(mustReconcile && !draft\.reconciled\)/);
  assert.match(editorSource, /save\(next, \{ index: draft\.index === null \? next\.length - 1 : draft\.index, reconciled: mustReconcile \}\)/);
});

const KEYS = ['planMedDosesPerDay', 'planMedNotStatedHint', 'planMedIntervalDays', 'planMedWeekdays', 'planMedAsNeeded', 'planMedAsNeededNo', 'planMedAsNeededYes', 'planMedCourseDays', 'planMedOpenCourse', 'planMedOpenCourseNo', 'planMedOpenCourseYes', 'planMedScheduleReconcile', 'planMedScheduleReconcileRequired', 'planMedScheduleContradicts', 'planEditInteger', 'planMedDoseTimesHint', 'planRefusal_MEDICATION_TIMING_UNCONFIRMED', 'planRefusal_MEDICATION_TIMING_CONTRADICTORY'];
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: every schedule sentence and both server refusals are worded`, () => {
    for (const key of KEYS) assert.ok(typeof dictionaries[lang][key] === 'string' && dictionaries[lang][key].trim(), key);
    if (lang !== 'en') for (const key of KEYS) assert.notEqual(dictionaries[lang][key], dictionaries.en[key], `${lang} ${key} is English`);
    assert.ok(dictionaries[lang].planEditInteger.includes('{field}') && dictionaries[lang].planEditInteger.includes('{min}') && dictionaries[lang].planEditInteger.includes('{max}'));
  });
}
check('the dose-time hint no longer promises reminders for a proposal awaiting reconciliation', () => {
  assert.doesNotMatch(dictionaries.en.planMedDoseTimesHint, /^Reminders are sent at these times/);
});
finish();
