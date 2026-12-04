/* AN ACTIVATION IS SHOWN ONLY ON A WHOLE, WELL-FORMED RECEIPT.

   THE DEFECT THIS GUARDS (independent audit ASTRA-04, 2026-10-09).
   readActivationReceipt (lib/job-contract.ts) checked identity only, so a body
   with no revision and "not-a-date" timestamps was taken as proof that the plan
   was approved and delivered; the review gate then announced delivery and set
   the job's edit_count from a missing field.

   The contract is ApproveActivateResponse (rec-engine and rec-host
   api/schemas.py), every field required, timestamps written by
   datetime.isoformat(). Asserts: a complete receipt is accepted (with and
   without a UTC offset); each missing or malformed field refuses it; a
   receipt for another job, patient or reviewed revision refuses it; and the
   approval path passes the revision it approved.
   Run: node scripts/test-activation-receipt.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner } = require('./support/tsx-harness.cjs');

const { readActivationReceipt } = createLoader().load('src/lib/job-contract.ts');
const { check, finish } = runner('an activation is shown only on a whole receipt');

const receipt = {
  job_id: 'synthetic-job', plan_id: 12, patient_id: 7, status: 'delivered', version_number: 1.0,
  reviewed_edit_count: 3, activated_edit_count: 3, approved_at: '2026-10-09T08:00:00.123456+00:00',
  delivered_at: '2026-10-09T08:00:01+00:00', visibility_max_phase: 1, output_language: 'ru', replayed: false,
};
const read = (body, expected) => readActivationReceipt(body, 'synthetic-job', 7, expected);

check('a complete receipt is accepted', () => assert.ok(read(receipt)));
check('a naive isoformat timestamp (no offset) and a Z timestamp are accepted', () => {
  assert.ok(read({ ...receipt, approved_at: '2026-10-09T08:00:00', delivered_at: '2026-10-09T08:00:00Z' }));
});
check('the reviewed revision must be the one approved', () => {
  assert.ok(read(receipt, 3));
  assert.equal(read(receipt, 2), null);
});
check('ASTRA-04: the audit body (no revision, invalid timestamps) is refused', () => {
  const audit = { job_id: 'synthetic-job', patient_id: 7, status: 'delivered', plan_id: 12, approved_at: 'not-a-date', delivered_at: 'not-a-date' };
  assert.equal(read(audit), null);
});
const REQUIRED = Object.keys(receipt);
for (const field of REQUIRED) {
  check(`a receipt without ${field} is refused`, () => {
    const copy = { ...receipt };
    delete copy[field];
    assert.equal(read(copy), null);
  });
}
const MALFORMED = [
  ['job_id', 'another-job'], ['patient_id', 8], ['status', 'approved'], ['plan_id', 0], ['plan_id', 1.5],
  ['version_number', 0], ['version_number', '1'], ['version_number', Number.NaN],
  ['reviewed_edit_count', -1], ['reviewed_edit_count', 2.5], ['reviewed_edit_count', null],
  ['activated_edit_count', -1], ['activated_edit_count', '3'],
  ['approved_at', 'not-a-date'], ['approved_at', '2026-13-45T99:99:00'], ['approved_at', '9 October 2026'], ['approved_at', ''],
  ['delivered_at', 'not-a-date'], ['delivered_at', 1760000000],
  ['visibility_max_phase', 0], ['visibility_max_phase', 1.5],
  ['output_language', ''], ['output_language', 3], ['replayed', 'false'], ['replayed', null],
];
for (const [field, value] of MALFORMED) {
  check(`a receipt with ${field}=${JSON.stringify(value)} is refused`, () => assert.equal(read({ ...receipt, [field]: value }), null));
}
check('not an object is refused', () => {
  for (const body of [null, undefined, 'delivered', [], 42]) assert.equal(read(body), null);
});
check('the approval path names the revision it approved', () => {
  const gate = fs.readFileSync(path.join(__dirname, '../src/components/doctor-plan-review-gate.tsx'), 'utf8');
  assert.match(gate, /readActivationReceipt\(await response\.json\(\), jobId, job\?\.patient_id \?\? -1, reviewState\.review\.readiness\.revision\)/);
  assert.match(gate, /expected_edit_count: reviewState\.review\.readiness\.revision/);
});

/* RUN 4 (ASTRA-04 PARTIAL): the counts were checked separately, Date.parse
   normalized impossible dates, and any non-empty language was accepted. The
   engine defines activated == reviewed (approval records the review with
   counts_as_edit=False; activate_use_case.receipt_contract_problem refuses any
   other receipt) and declares the plan languages in ApproveActivateResponse. */
check('ASTRA-04: an activated revision below or above the reviewed one is not delivery of this plan', () => {
  for (const activated of [2, 4, 999, 0]) {
    assert.equal(read({ ...receipt, activated_edit_count: activated }), null, String(activated));
    assert.equal(read({ ...receipt, activated_edit_count: activated }, 3), null, `${activated} with the approved revision`);
  }
  assert.ok(read({ ...receipt, reviewed_edit_count: 0, activated_edit_count: 0 }, 0), 'an unedited plan');
});
check('ASTRA-04: impossible calendar dates are refused, not normalized', () => {
  for (const value of ['2026-02-30T08:00:00Z', '2026-02-29T08:00:00Z', '2026-04-31T08:00:00+05:00', '2026-10-09T24:00:00Z', '2026-10-09T08:60:00Z', '2026-10-09T08:00:60Z', '2026-10-09T08:00:00+24:00', '2026-00-10T08:00:00Z', '2026-10-00T08:00:00Z']) {
    assert.equal(read({ ...receipt, approved_at: value }), null, value);
    assert.equal(read({ ...receipt, delivered_at: value }), null, value);
  }
  assert.ok(read({ ...receipt, approved_at: '2028-02-29T23:59:59.999999+05:00' }), 'a real leap day');
  assert.ok(read({ ...receipt, approved_at: '2026-12-31T00:00:00-12:00' }));
});
check('ASTRA-04: output_language is one of the plan languages, nothing else', () => {
  for (const language of ['en', 'ru', 'uz', 'uz-cyrl']) assert.ok(read({ ...receipt, output_language: language }), language);
  for (const language of ['xx-invalid', 'uz-Cyrl', 'uz-cy', 'RU', ' ru', 'english']) assert.equal(read({ ...receipt, output_language: language }), null, language);
});
finish();
