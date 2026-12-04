/* The recorded job records state contracts C3 and C4, and the reader the app
 * uses accepts them and nothing that names another job or status. */
import { expect, test } from '@playwright/test';

import { JOB_RECORDS_V1, type JobRecordName } from './fixtures/job-records';
import { readActivationReceipt, readEnqueued, readJobRecord, type JobPhase } from '../src/lib/job-contract';

const entries = Object.entries(JOB_RECORDS_V1) as Array<[JobRecordName, (typeof JOB_RECORDS_V1)[JobRecordName]]>;
const contract = entries.filter(([name]) => !name.startsWith('legacy-'));
const TERMINAL = new Set(['succeeded', 'approving', 'approved', 'rejected', 'needs_clinician_input', 'failed', 'cancelled']);

test('every contract record carries exactly three phases, in order, with timestamps', () => {
  for (const [name, job] of contract) {
    const phases = job.phases as JobPhase[];
    expect(phases.map((p) => p.id), name).toEqual(['understanding', 'constructing', 'verifying']);
    for (const phase of phases) {
      expect(['pending', 'active', 'done', 'failed', 'skipped'], `${name}.${phase.id}`).toContain(phase.state);
      expect(phase, `${name}.${phase.id}`).toHaveProperty('started_at');
      expect(phase, `${name}.${phase.id}`).toHaveProperty('completed_at');
    }
  }
});

test('server_time is on every contract record; poll_after_ms only while the job can move', () => {
  for (const [name, job] of contract) {
    expect(Number.isFinite(Date.parse(String(job.server_time))), name).toBe(true);
    if (TERMINAL.has(job.status)) expect(job.poll_after_ms, name).toBeUndefined();
    else expect(job.poll_after_ms, name).toBe(2000);
  }
});

test('a clinical outcome is a hold, a technical one is a failure that says whether it retries (C3 outcome_kind)', () => {
  for (const [name, job] of contract) {
    if (job.status === 'needs_clinician_input') {
      expect(job.outcome_kind, name).toBe('clinical');
      expect(job.result?.hold?.kind, name).toBe('clinical');
    }
    if (job.status === 'failed') {
      expect(job.outcome_kind, name).toBe('technical');
      expect(typeof job.retryable, name).toBe('boolean');
    }
    // A deploy that changed the prompt, schema or policy under a job is transient and retryable; its retry is a full new run (C5).
    if (job.error_code === 'CONTRACT_CHANGED') expect([job.failure_class, job.retryable], name).toEqual(['transient', true]);
    if (job.outcome_kind === 'clinical') expect(job.status, name).toBe('needs_clinician_input');
    // failure_class keeps today's four values; it never carries the outcome.
    if (job.failure_class != null) expect(['transient', 'validation', 'clinical', 'data'], name).toContain(job.failure_class);
    // C4 rows (finding_id, message_key) live inside a produced plan. A held
    // record's result.findings is the pipeline's own list (rule_kind/kind
    // rows), which the route returns as stored (backend candidate_runner
    // clinical_context_assessment); needs-clinician-input.json carries it.
    if (job.result?.findings?.some((row) => row.finding_id && row.message_key)) expect(['succeeded', 'approving', 'approved', 'rejected'], name).toContain(job.status);
  }
});

test('the reader refuses a record for another job, another patient or an unknown status', () => {
  const job = JOB_RECORDS_V1['author-running'];
  expect(readJobRecord(job, job.job_id, 42)).not.toBeNull();
  expect(readJobRecord(job, 'someotherjob01')).toBeNull();
  expect(readJobRecord(job, job.job_id, 43)).toBeNull();
  expect(readJobRecord({ ...job, status: 'thinking' }, job.job_id)).toBeNull();
  expect(readJobRecord(null, job.job_id)).toBeNull();
});

test('a generation receipt is 202, or 200 only when it joined an active job (C6)', () => {
  expect(readEnqueued({ job_id: 'j1', status: 'queued' }, 202)).not.toBeNull();
  expect(readEnqueued({ job_id: 'j1', status: 'running', joined: true }, 200)).not.toBeNull();
  expect(readEnqueued({ job_id: 'j1', status: 'running' }, 200)).toBeNull();
  expect(readEnqueued({ job_id: null, status: 'failed' }, 202)).toBeNull();
  expect(readEnqueued({ job_id: 'j1', status: 'queued', replayed: 'yes' }, 202)).toBeNull();
  /* v2 (routes.py enqueue_plan_job, C-C4): an identical request whose plan
     succeeded is answered 200 with that job, `reused: true`, `joined: false`,
     and no new run. It was rejected as unconfirmed here. */
  const reused = readEnqueued({ job_id: 'j1', status: 'succeeded', replayed: false, joined: false, reused: true, documents_not_attached: [] }, 200);
  expect(reused).not.toBeNull();
  expect(reused?.reused).toBe(true);
  expect(readEnqueued({ job_id: 'j1', status: 'succeeded', reused: 'yes' }, 200)).toBeNull();
  // NEVER-FAIL d34: the ids left out of the generation travel with the receipt.
  expect(readEnqueued({ job_id: 'j1', status: 'queued', documents_not_attached: [7, 9] }, 202)?.documents_not_attached).toEqual([7, 9]);
  expect(readEnqueued({ job_id: 'j1', status: 'queued', documents_not_attached: ['7'] }, 202)).toBeNull();
});

test('an activation receipt is accepted only for this job and patient, delivered (C7)', () => {
  const receipt = { job_id: 'j1', plan_id: 91, patient_id: 42, status: 'delivered', version_number: 1, reviewed_edit_count: 0, activated_edit_count: 0, approved_at: '2026-09-12T10:10:00Z', delivered_at: '2026-09-12T10:10:00Z', visibility_max_phase: 1, output_language: 'en', replayed: false };
  expect(readActivationReceipt(receipt, 'j1', 42)).not.toBeNull();
  expect(readActivationReceipt(receipt, 'j1', 43)).toBeNull();
  expect(readActivationReceipt({ ...receipt, status: 'approved' }, 'j1', 42)).toBeNull();
  expect(readActivationReceipt({ ...receipt, plan_id: 0 }, 'j1', 42)).toBeNull();
});
