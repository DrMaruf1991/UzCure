import { readJobRecord, type JobRecord } from '../../../src/lib/job-contract';
import { readPlanReview } from '../../../src/lib/plan-review-contract';
import capture from './exchange.json';

const identities = { workspace: '38d3764e4bbe46bb80951fe2cacc3a41', locations: '96ce8010dac4456d836a0332f03efae4', media: 'f7bbef71e97d498d93542ae42e9de2e4' };
type Variant = keyof typeof identities;
function checked(body: unknown, name: Variant, revision = 0): JobRecord {
  const job = readJobRecord(body, identities[name], 42);
  if (!job || job.status !== 'succeeded' || job.edit_count !== revision || !readPlanReview(job).available)
    throw new Error(`The ${name} capture lost its whole patient-bound review/revision`);
  return job;
}
if (capture.schema !== 'uzcure-workspace-browser-exchanges/1' || !capture.synthetic || capture.provenance.provider_calls !== 0)
  throw new Error('Workspace captures require successful offline owner provenance');
const jobs = Object.fromEntries(Object.keys(identities).map(name => [name, checked(capture.variants[name as Variant].job, name as Variant)])) as Record<Variant, JobRecord>;
const editedJob = checked(capture.variants.workspace.edited_job, 'workspace', 1);
const confirmedJob = checked(capture.variants.media.confirmed_job, 'media', 1);
const media = capture.variants.media;
const preview = media.preview.body;
if (capture.variants.workspace.edit_response.status !== 200 || capture.variants.media.confirm.status !== 200
    || capture.variants.media.confirm_before_inspect_status !== 409 || capture.variants.media.preview.status !== 201
    || capture.variants.media.inspect.status !== 200 || capture.variants.media.playback.status !== 200)
  throw new Error('Workspace edits and media must retain their actual accepted/rejected owner exchanges');
if (preview.patient_id !== 42 || preview.edit_count !== 0 || preview.exercise_path !== 'phases.0.exercises.1'
    || !preview.preview_path.startsWith(`/plans/jobs/${identities.media}/media/`)
    || media.inspect.body.asset_id !== preview.asset_id || media.inspect.body.edit_count !== 0
    || media.confirm.body.asset_id !== preview.asset_id || media.confirm.body.job_id !== identities.media
    || media.confirm.body.patient_id !== 42 || media.confirm.body.edit_count !== 1
    || media.confirm_request.preview_token !== preview.preview_token)
  throw new Error('The workspace media capture lost its exact patient, asset or revision binding');

export function workspaceJob(name: Variant = 'workspace') { return structuredClone(jobs[name]); }
export function workspaceEditExchange() { return structuredClone({ ...capture.variants.workspace, job: jobs.workspace, editedJob }); }
export function workspaceMediaExchange() { return structuredClone({ ...capture.variants.media, job: jobs.media, confirmedJob }); }
