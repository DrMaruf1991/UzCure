/* Whole current server exchange. Never attach its review to another plan. */
import { readActivationReceipt, readJobRecord } from '../../../src/lib/job-contract';
import { readPlanReview } from '../../../src/lib/plan-review-contract';
import exchange from './v1/exchange.json';
import atomic from './v1/atomic-exchange.json';

function readCapturedJob(body: { job_id: string }, status: 'succeeded' | 'rejected' | 'approved') {
  const job = readJobRecord(body, body.job_id, 42);
  if (!job || job.status !== status || !readPlanReview(job).available) {
    throw new Error(`The captured ${status} job must retain its whole patient-bound review`);
  }
  return job;
}
const succeededJob = readCapturedJob(exchange.succeeded_job, 'succeeded');
const rejectedJob = readCapturedJob(exchange.rejected_job, 'rejected');
if (exchange.schema !== 'uzcure-zero-phase-safety-exchange/1' || !exchange.synthetic
    || exchange.succeeded_job.result.phases.length !== 0
    || exchange.succeeded_job.review.readiness.ready_for_decision
    || !exchange.succeeded_job.review.readiness.blockers.some(row => row.reason === 'DRAFT_HAS_NO_PLAN')
    || exchange.approve_response.status !== 409 || exchange.approve_response.body.reason !== 'DRAFT_HAS_NO_PLAN'
    || exchange.reject_response.status !== 200 || exchange.activation_response.status !== 404
    || rejectedJob.job_id !== succeededJob.job_id || rejectedJob.edit_count !== succeededJob.edit_count
    || exchange.provenance.provider_calls !== 0 || exchange.provenance.persisted_plans !== 0
    || exchange.provenance.activation_receipts !== 0) {
  throw new Error('The no-question case must remain blocked and close without a delivered plan');
}
const captured = { succeededJob, rejectedJob, approveRequest: exchange.approve_request,
  approveResponse: exchange.approve_response, rejectRequest: exchange.reject_request,
  rejectResponse: exchange.reject_response, activationResponse: exchange.activation_response };
export function zeroPhaseSafetyExchange() { return structuredClone(captured); }

const atomicSucceeded = readCapturedJob(atomic.succeeded_job, 'succeeded');
const atomicApproved = readCapturedJob(atomic.approved_job, 'approved');
const atomicReceipt = readActivationReceipt(atomic.approve_response.body, atomicSucceeded.job_id, 42, atomicSucceeded.edit_count);
const atomicReplay = readActivationReceipt(atomic.activation_response.body, atomicSucceeded.job_id, 42, atomicSucceeded.edit_count);
if (atomic.schema !== 'uzcure-atomic-activation-fixture/1' || atomic.approve_response.status !== 201
    || atomic.activation_response.status !== 200 || !atomicReceipt || !atomicReplay
    || atomicReceipt.replayed || !atomicReplay.replayed || atomicReceipt.plan_id !== atomicReplay.plan_id
    || atomicApproved.job_id !== atomicSucceeded.job_id || atomicApproved.edit_count !== atomicSucceeded.edit_count
    || atomic.approve_request.critical_safety_acknowledged !== false
    || atomic.approve_request.finding_dispositions.length !== 0) {
  throw new Error('The positive safety exchange must retain the exact UI request and atomic delivery identity');
}
const positive = { succeededJob: atomicSucceeded, approvedJob: atomicApproved,
  activationReceipt: atomicReceipt, replayReceipt: atomicReplay, approveRequest: atomic.approve_request };
export function safetyAtomicExchange() { return structuredClone(positive); }
