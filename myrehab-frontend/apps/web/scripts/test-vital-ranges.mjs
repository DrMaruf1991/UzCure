import assert from 'node:assert/strict';
import { findStatement, planSave, prefill } from '../src/components/uz/patient360/vital-ranges.ts';

const none = () => false;
const empty = prefill(null);
const filled = (o) => ({ ...empty, ...o });

// Nothing saved and nothing entered: no-op.
assert.equal(planSave(empty, null).kind, 'noop');
// First save names no version.
const first = planSave(filled({ heart_rate: { low: '50', high: '100,5' } }), null);
assert.deepEqual(first, { kind: 'save', body: { state: 'present', value: { heart_rate: { low: 50, high: 100.5 } }, expected_version: null } });
// Crossed and unparseable limits are refused.
assert.equal(planSave(filled({ spo2: { low: '95', high: '90' } }), null).kind, 'invalid');
assert.equal(planSave(filled({ spo2: { low: 'x', high: '' } }), null).kind, 'invalid');
// Clear: v1 present -> not_recorded, naming v1.
const v1 = { field: 'vital_ranges', version: 1, field_state: 'present', value: { heart_rate: { low: 50, high: 100 } } };
assert.deepEqual(prefill(v1).heart_rate, { low: '50', high: '100' });
assert.deepEqual(planSave(empty, v1), { kind: 'save', body: { state: 'not_recorded', value: null, expected_version: 1 } });
// After the clear the row is v2, not_recorded, null value: it is still the statement, and a new set names v2.
const v2 = { field: 'vital_ranges', version: 2, field_state: 'not_recorded', value: null };
assert.equal(findStatement([{ field: 'x', version: 9, field_state: 'present', value: 1 }, v2], none), v2);
assert.equal(planSave(prefill(v2), v2).kind, 'noop'); // cleared form on a cleared statement: no repeat versions
assert.equal(planSave(filled({ temperature: { low: '36', high: '' } }), v2).body.expected_version, 2);
// An unchanged Save on a present statement writes nothing.
assert.equal(planSave(prefill(v1), v1).kind, 'noop');
assert.equal(planSave(filled({ heart_rate: { low: '50', high: '101' } }), v1).kind, 'save');
console.log('vital-ranges: ok');
