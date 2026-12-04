/* FE-3: the composer's "previous plans" card read the doctor's latest 100 jobs
   across every patient and filtered them on the client, so a patient whose
   plans were all older than the doctor's 100 newest jobs read "No plans yet for
   this patient.", and the same list was asked again on every patient switch.
   The card now asks the list route for that patient (patient_id, the route's
   own filter) and keeps each answer for the screen.
   The fake server below implements the list route's contract (routes.py
   list_plan_jobs: newest first, `limit` <= 100, optional `patient_id`).
   Run: node scripts/test-patient-history.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, root, runner } = require('./support/tsx-harness.cjs');

const history = createLoader().load('src/lib/patient-plan-history.ts');
const { check, finish } = runner('previous plans are read for the patient');
const composer = fs.readFileSync(path.join(root, 'src/components/doctor-plans-gate.tsx'), 'utf8');

/* 120 jobs, newest first: 118 for other patients, and patient 7's two plans the oldest. */
const JOBS = Array.from({ length: 120 }, (_, i) => ({ job_id: `j${i}`, patient_id: i >= 118 ? 7 : 100 + (i % 9), status: 'succeeded', created_at: new Date(Date.UTC(2026, 8, 30) - i * 3600e3).toISOString() }));
function listRoute(url) {
  const query = new URL(url, 'https://api.example').searchParams;
  const limit = Math.min(Number(query.get('limit') || 24), 100);
  const patient = query.has('patient_id') ? Number(query.get('patient_id')) : null;
  const rows = JOBS.filter((job) => patient === null || job.patient_id === patient);
  return { items: rows.slice(0, limit), total: rows.length, limit };
}

check('the root, reproduced: the latest-100 list filtered on the client finds none of patient 7\'s plans', () => {
  const old = listRoute('/plans/jobs?limit=100').items.filter((job) => job.patient_id === 7);
  assert.equal(old.length, 0);
});
check('asked for the patient, both plans are there, with the true total', () => {
  const read = history.readPatientHistory(listRoute(history.patientHistoryPath(7)), 7);
  assert.deepEqual(Array.from(read.items, (job) => job.job_id), ['j118', 'j119']);
  assert.equal(read.total, 2);
});
check('a row naming another patient is never painted as this patient\'s', () => {
  const read = history.readPatientHistory({ items: [{ job_id: 'x', patient_id: 8 }, { job_id: 'y', patient_id: 7 }], total: 2 }, 7);
  assert.deepEqual(Array.from(read.items, (job) => job.job_id), ['y']);
});
check('the composer asks per patient, never the latest-100 list', () => {
  assert.match(composer, /apiFetch\(patientHistoryPath\(patient\)/);
  assert.doesNotMatch(composer, /\/plans\/jobs\?limit=100'/);
});
check('a patient already answered is not asked again on a switch back (only a retry asks again)', () => {
  assert.match(composer, /if \(held && held\.token === jobsToken && held\.state === 'ready'\) return;/);
});

finish();
