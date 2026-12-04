const assert = require('node:assert/strict');
const { createLoader } = require('./support/tsx-harness.cjs');
const { readVideoCandidates } = createLoader().load('src/lib/video-candidates.ts');
const scope = { jobId: 'job1', patientId: 1, revision: 0, masterRevision: 'master-1', exercisePath: 'phases.0.exercises.0' };
const candidate = {
  candidate_id: 'a'.repeat(64), association_id: 7, asset_id: 'asset-1', content_sha256: 'b'.repeat(64), content_type: 'video/mp4',
  source_registry_id: 'SOURCE', source_exercise_version: 2, association: 'reviewed_for_namesake_exercise', review_state: 'approved',
  segment: { start_seconds: 5, end_seconds: 12 }, preview_endpoint: `/plans/jobs/job1/media/candidates/${'a'.repeat(64)}/preview`,
  state: 'QUARANTINED', clinical_review_state: 'UNREVIEWED_FOR_THIS_EXERCISE', target_match: 'doctor_confirmation_required',
};
const receipt = { patient_id: 1, edit_count: 0, master_revision: 'master-1', exercise_path: scope.exercisePath, registry_id: 'TARGET', state: 'CANDIDATES_AVAILABLE', candidates: [candidate] };
assert.deepEqual(readVideoCandidates(receipt, scope), receipt, 'managed source association must be readable without a fabricated raw URL');
for (const delta of [{ patient_id: 2 }, { edit_count: 1 }, { master_revision: 'master-2' }, { exercise_path: 'phases.0.exercises.1' }, { state: 'NOT_FOUND' }, { candidates: [candidate, candidate] }]) {
  assert.equal(readVideoCandidates({ ...receipt, ...delta }, scope), null);
}
for (const delta of [
  { candidate_id: 'a'.repeat(24) }, { association_id: 0 }, { source_exercise_version: 0 }, { asset_id: '' },
  { content_sha256: 'unverified' }, { content_type: 'text/html' }, { source_registry_id: '' }, { review_state: 'invented' },
  { state: 'BOUND' }, { target_match: 'approved' }, { association: 'clinical_equivalence' },
  { clinical_review_state: 'REVIEWED' }, { preview_endpoint: 'https://foreign.invalid/preview' },
  { preview_endpoint: `/plans/jobs/other/media/candidates/${candidate.candidate_id}/preview` },
  { preview_endpoint: `/plans/jobs/job1/media/candidates/${'c'.repeat(64)}/preview` },
  { segment: { start_seconds: -1, end_seconds: 4 } }, { segment: { start_seconds: 5, end_seconds: 5 } },
  { segment: { start_seconds: 0, end_seconds: Infinity } }, { source_url: 'https://public.invalid/video.mp4' },
]) assert.equal(readVideoCandidates({ ...receipt, candidates: [{ ...candidate, ...delta }] }, scope), null, JSON.stringify(delta));
assert.ok(readVideoCandidates({ ...receipt, candidates: [{ ...candidate, segment: null }] }, scope));
assert.ok(readVideoCandidates({ ...receipt, candidates: [{ ...candidate, association: 'reviewed_for_this_exercise', clinical_review_state: 'REVIEWED' }] }, scope));
assert.ok(readVideoCandidates({ ...receipt, candidates: [{ ...candidate, association: 'pending_review_for_this_exercise', review_state: 'pending' }] }, scope), 'pending source may be displayed, never silently relabeled reviewed');
assert.equal(readVideoCandidates(receipt, { ...scope, jobId: undefined }), null, 'admission route must bind the displayed job');
assert.equal(readVideoCandidates(receipt, { ...scope, masterRevision: undefined }), null, 'active master cannot use historical absence');
assert.ok(readVideoCandidates({ ...receipt, master_revision: null }, { ...scope, masterRevision: null }), 'genuine historical absence is explicit');
console.log('PASS managed candidate identity, master/revision/path, reviewed-source semantics, segment and route guards');
const { readMediaPreview } = createLoader().load('src/lib/media-preview.ts');
const preview = { asset_id: 'plan-asset', preview_token: 'test-token', preview_path: '/plans/jobs/job1/media/plan-asset/content',
  patient_id: 1, edit_count: 0, exercise_path: scope.exercisePath, segment: candidate.segment,
  registry_candidate: { candidate_id: candidate.candidate_id, association_id: 7, source_registry_id: 'SOURCE',
    source_exercise_version: 2, asset_id: 'asset-1', content_sha256: candidate.content_sha256,
    review_state: 'approved', target_match: 'doctor_confirmation_required' } };
assert.ok(readMediaPreview(preview, scope, candidate));
for (const delta of [{ patient_id: 2 }, { edit_count: 1 }, { exercise_path: 'phases.0.exercises.1' }, { preview_path: '/plans/jobs/other/media/plan-asset/content' }, { preview_token: '' }, { registry_candidate: null }, { segment: null }, { segment: { start_seconds: 0, end_seconds: 12 } }]) {
  assert.equal(readMediaPreview({ ...preview, ...delta }, scope, candidate), null);
}
for (const delta of [{ candidate_id: 'c'.repeat(64) }, { association_id: 8 }, { source_registry_id: 'OTHER' }, { source_exercise_version: 3 }, { asset_id: 'changed-source' }, { content_sha256: 'd'.repeat(64) }, { review_state: 'pending' }, { target_match: 'approved' }]) {
  assert.equal(readMediaPreview({ ...preview, registry_candidate: { ...preview.registry_candidate, ...delta } }, scope, candidate), null);
}
console.log('PASS preview binds the exact candidate source, plan row, immutable content and configured segment');
