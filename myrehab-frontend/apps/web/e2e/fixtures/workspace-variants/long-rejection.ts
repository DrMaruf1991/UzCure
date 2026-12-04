import { readJobRecord, type JobRecord } from '../../../src/lib/job-contract';
import { readPlanReview } from '../../../src/lib/plan-review-contract';
import exchange from './long-rejection.json';

const identity = exchange.succeeded_job;
const job = readJobRecord(identity, identity.job_id, 42);
const rejectedJob = readJobRecord(exchange.rejected_job, identity.job_id, 42);
if (exchange.schema !== 'uzcure-long-rejection-exchange/1' || !exchange.synthetic
    || exchange.provenance.provider_calls !== 0 || exchange.provenance.persisted_plans !== 0
    || exchange.provenance.activation_receipts !== 0 || exchange.activation_response.status !== 404
    || !job || !rejectedJob || !readPlanReview(job).available || !readPlanReview(rejectedJob).available
    || job.status !== 'succeeded' || rejectedJob.status !== 'rejected'
    || job.edit_count !== 0 || rejectedJob.edit_count !== 0 || exchange.reject_response.status !== 200
    || exchange.reject_response.body.job_id !== identity.job_id || Object.keys(exchange.reject_request).length !== 0) {
  throw new Error('The long-plan closure must retain its whole current patient-bound server exchange');
}
const capturedJob: JobRecord = job;
const capturedRejectedJob: JobRecord = rejectedJob;

export function longRejectionExchange() {
  return structuredClone({ job: capturedJob, rejectedJob: capturedRejectedJob, request: exchange.reject_request, response: exchange.reject_response });
}
