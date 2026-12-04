/* One complete synthetic exchange captured through the real atomic route.
 * Keep the job's result, review and patient binding together. Legacy C3/C4
 * records remain in job-records/v1 and are never made approvable here. */
import { readActivationReceipt, readJobRecord, type JobRecord } from '../../../src/lib/job-contract';
import { readPlanReview } from '../../../src/lib/plan-review-contract';
import { PATIENT_ID } from '../job-records';
import exchange from './v1/exchange.json';

function readCapturedJob(body: { job_id: string }, status: 'succeeded' | 'approved'): JobRecord {
  const job = readJobRecord(body, body.job_id, PATIENT_ID);
  if (!job || job.status !== status || !readPlanReview(job).available) {
    throw new Error(`The captured ${status} job must retain its patient-bound review contract`);
  }
  return job;
}

const succeededJob = readCapturedJob(exchange.succeeded_job, 'succeeded');
const approvedJob = readCapturedJob(exchange.approved_job, 'approved');
const activationReceipt = readActivationReceipt(exchange.approve_response.body, succeededJob.job_id, PATIENT_ID, succeededJob.edit_count);
const replayReceipt = readActivationReceipt(exchange.activation_response.body, succeededJob.job_id, PATIENT_ID, succeededJob.edit_count);
if (exchange.schema !== 'uzcure-atomic-activation-fixture/1' || exchange.approve_response.status !== 201
    || exchange.activation_response.status !== 200 || !activationReceipt || !replayReceipt
    || activationReceipt.replayed || !replayReceipt.replayed
    || approvedJob.job_id !== succeededJob.job_id || approvedJob.edit_count !== succeededJob.edit_count
    || activationReceipt.plan_id !== replayReceipt.plan_id) {
  throw new Error('The captured atomic exchange must bind one job, patient and reviewed revision');
}

/** Each test owns its whole captured exchange; no shared plan can be edited. */
const capturedExchange = { succeededJob, approvedJob, activationReceipt, replayReceipt, approveRequest: exchange.approve_request };
export function atomicExchange() {
  return structuredClone(capturedExchange);
}
