import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CLINICAL_CONTEXT_FIELDS, REHABILITATION_CONTEXT_FIELDS, completeContextEntries, readContextEntry } from '../src/components/uz/patient360/field-state.ts';

test('HTTP200 empty context names every missing field without asserting clinical absence', () => {
  for (const fields of [CLINICAL_CONTEXT_FIELDS, REHABILITATION_CONTEXT_FIELDS]) {
    const rows = completeContextEntries([], fields);
    assert.deepEqual(rows.map(r => r.field), fields);
    assert.ok(rows.every(r => r.field_state === 'unknown' && r.value === null && r.source === null));
  }
});

test('partial context preserves explicit states, zero values, repeated facts and future fields', () => {
  const entries = [
    { field: 'baseline_pain', field_state: 'present', value: 0 },
    { field: 'walking_aid', field_state: 'not_applicable', value: null },
    { field: 'patient_goals', field_state: 'not_recorded', value: null },
    { field: 'allergy', field_state: 'present', value: 'One' },
    { field: 'allergy', field_state: 'withheld', value: 'Two' },
    { field: 'future_field', field_state: 'stale', value: 'Recorded' },
  ].map(readContextEntry);
  const rows = completeContextEntries(entries, REHABILITATION_CONTEXT_FIELDS);
  assert.deepEqual(rows.slice(0, entries.length), entries);
  assert.equal(rows.filter(r => r.field === 'patient_goals').length, 1);
  assert.equal(rows.find(r => r.field === 'functional_level').field_state, 'unknown');
});

test('missing wire states do not turn existing values into unverified facts', () => {
  assert.equal(readContextEntry({ field: 'diagnosis', value: 'Unstated' }).field_state, 'unknown');
});
