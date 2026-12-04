/* Whole synthetic exchanges from the current GET/Edit/atomic owners on
 * isolated PostgreSQL. Never attach a review to a changed or legacy plan. */
import { readActivationReceipt, readJobRecord, type JobRecord } from '../../../src/lib/job-contract';
import { readPlanReview } from '../../../src/lib/plan-review-contract';
import exchange from './v1/exchange.json';
import extras from './v1/extra-exchanges.json';

const expected = {
  default_job: { job: 'rgvisualplan0001', patient: 42, revision: 0 },
  russian_job: { job: 'rgvisualplan0001', patient: 42, revision: 0 },
  media_job: { job: 'media-answer-job-0001', patient: 7, revision: 2 },
} as const;
export type BrowserVariantName = keyof typeof expected;

function readCapturedJob(body: unknown, name: BrowserVariantName, status = 'succeeded', revision: number = expected[name].revision): JobRecord {
  const identity = expected[name];
  const job = readJobRecord(body, identity.job, identity.patient);
  if (!job || job.status !== status || job.edit_count !== revision || !readPlanReview(job).available) {
    throw new Error(`The captured ${name} must retain its whole patient-bound review and revision`);
  }
  return job;
}

if (exchange.schema !== 'uzcure-browser-variant-exchanges/1' || !exchange.synthetic
    || Object.keys(exchange.variant_errors).length !== 0 || exchange.provenance.provider_calls !== 0
    || !/^[a-f0-9]{40}$/.test(exchange.provenance.backend_commit)) {
  throw new Error('The captured browser variants require successful offline producer provenance');
}
const succeededJobs = Object.fromEntries(Object.keys(expected).map((name) => {
  const key = name as BrowserVariantName;
  return [key, readCapturedJob(exchange.variants[key].succeeded_job, key)];
})) as Record<BrowserVariantName, JobRecord>;
const editedJob = readCapturedJob(exchange.variants.default_job.edited_job, 'default_job', 'succeeded', 1);
const editReply = exchange.variants.default_job.edit_response;
if (editReply.status !== 200 || editReply.body.job_id !== succeededJobs.default_job.job_id
    || editReply.body.edit_count !== editedJob.edit_count || editedJob.edit_count !== succeededJobs.default_job.edit_count! + 1) {
  throw new Error('The captured edit must bind the real successor revision');
}
const media = exchange.variants.media_job;
const approvedMedia = readCapturedJob(media.approved_job, 'media_job', 'approved');
const mediaReceipt = readActivationReceipt(media.approve_response.body, expected.media_job.job, expected.media_job.patient, expected.media_job.revision);
const replayReceipt = readActivationReceipt(media.activation_response.body, expected.media_job.job, expected.media_job.patient, expected.media_job.revision);
if (media.approve_response.status !== 201 || media.activation_response.status !== 200
    || !mediaReceipt || !replayReceipt || mediaReceipt.replayed || !replayReceipt.replayed
    || mediaReceipt.plan_id !== replayReceipt.plan_id || media.approved_job.plan_id !== mediaReceipt.plan_id) {
  throw new Error('The captured media activation must retain its patient and reviewed revision');
}

export function browserJob(name: BrowserVariantName = 'default_job'): JobRecord {
  return structuredClone(succeededJobs[name]);
}
export function browserEditExchange() {
  return structuredClone({ job: succeededJobs.default_job, request: exchange.variants.default_job.edit_request, response: editReply, editedJob });
}
export function browserMediaExchange() {
  return structuredClone({ job: succeededJobs.media_job, request: media.approve_request, response: media.approve_response,
    approvedJob: approvedMedia, replay: media.activation_response, emptySafety: media.empty_safety_negative });
}

const extraIdentity = {
  decisions_only: 'ac5ab6a4934749b6856a5e3186548c78',
  required_days_gap: '48e38feb0a054072bdb1c1e09a2aef73',
  move_first_exercise: '8af50c3ac54a47c29c04ac3cd8edfe2e',
  whole_prescription: '64706db3b5e1449fa2dcf519ff1b57b4',
} as const;
type ExtraName = keyof typeof extraIdentity;
type ExtraEditName = Exclude<ExtraName, 'decisions_only'>;
function readExtraJob(body: unknown, name: ExtraName, status = 'succeeded', revision = 0): JobRecord {
  const job = readJobRecord(body, extraIdentity[name], 42);
  if (!job || job.status !== status || job.edit_count !== revision || !readPlanReview(job).available) {
    throw new Error(`The captured ${name} must retain its whole patient-bound review and revision`);
  }
  return job;
}
if (extras.schema !== 'uzcure-browser-extra-variant-exchanges/1' || !extras.synthetic
    || Object.keys(extras.variant_errors).length || extras.provenance.backend_commit !== exchange.provenance.backend_commit) {
  throw new Error('The captured additional cases must come from the same successful current producer');
}
const extraJobs = Object.fromEntries(Object.keys(extraIdentity).map(name => [name,
  readExtraJob(extras.variants[name as ExtraName].succeeded_job, name as ExtraName),
])) as Record<ExtraName, JobRecord>;
function readExtraEdit(name: ExtraEditName): { job: JobRecord; request: Record<string, unknown>; response: { status: number; body: unknown }; editedJob: JobRecord } {
  const variant = extras.variants[name];
  const edited = readExtraJob(variant.edited_job, name, 'succeeded', 1);
  if (variant.edit_response.status !== 200 || variant.edit_response.body.job_id !== extraIdentity[name]
      || variant.edit_response.body.edit_count !== 1 || variant.edit_request.expected_edit_count !== 0) {
    throw new Error(`The captured ${name} edit must bind its actual successor`);
  }
  return { job: extraJobs[name], request: variant.edit_request, response: variant.edit_response, editedJob: edited };
}
const extraEdits = {
  required_days_gap: readExtraEdit('required_days_gap'),
  move_first_exercise: readExtraEdit('move_first_exercise'),
  whole_prescription: readExtraEdit('whole_prescription'),
};
const decisions = extras.variants.decisions_only;
const decisionApproved = readExtraJob(decisions.approved_job, 'decisions_only', 'approved');
const decisionReceipt = readActivationReceipt(decisions.approve_response.body, extraIdentity.decisions_only, 42, 0);
const decisionReplay = readActivationReceipt(decisions.activation_response.body, extraIdentity.decisions_only, 42, 0);
if (decisions.stop_negative.response.status !== 409 || decisions.stop_negative.response.body.reason !== 'FINDING_STOPPED'
    || decisions.approve_response.status !== 201 || decisions.activation_response.status !== 200
    || !decisionReceipt || !decisionReplay || decisionReceipt.replayed || !decisionReplay.replayed
    || decisionReceipt.plan_id !== decisionReplay.plan_id || decisions.approved_job.plan_id !== decisionReceipt.plan_id) {
  throw new Error('The captured safety decision must retain actual Stop refusal and Acknowledge activation');
}
export function browserExtraEdit(name: ExtraEditName) { return structuredClone(extraEdits[name]); }
export function browserDecisionExchange() {
  return structuredClone({ job: extraJobs.decisions_only, request: decisions.approve_request, response: decisions.approve_response,
    approvedJob: decisionApproved, stop: decisions.stop_negative });
}
