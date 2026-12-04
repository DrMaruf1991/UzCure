import type { MediaPreview } from './job-contract';
import type { ManagedVideoCandidate, VideoCandidateScope } from './video-candidates';

/** The preview belongs to the requested plan row; a source candidate is never itself a binding. */
export function readMediaPreview(value: unknown, scope: VideoCandidateScope & { jobId: string }, candidate?: ManagedVideoCandidate): MediaPreview | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (row.patient_id !== scope.patientId || row.edit_count !== scope.revision || row.exercise_path !== scope.exercisePath
    || typeof row.asset_id !== 'string' || !/^[A-Za-z0-9-]{1,64}$/.test(row.asset_id)
    || typeof row.preview_token !== 'string' || !row.preview_token
    || row.preview_path !== `/plans/jobs/${scope.jobId}/media/${row.asset_id}/content`) return null;
  if (candidate) {
    const provenance = row.registry_candidate;
    if (!provenance || typeof provenance !== 'object' || Array.isArray(provenance)) return null;
    const source = provenance as Record<string, unknown>;
    for (const key of ['candidate_id', 'association_id', 'source_registry_id', 'source_exercise_version', 'asset_id', 'content_sha256'] as const) {
      if (source[key] !== candidate[key]) return null;
    }
    if (source.review_state !== 'approved' || source.target_match !== 'doctor_confirmation_required') return null;
    if (candidate.segment === null) {
      if (row.segment !== null) return null;
    } else {
      if (!row.segment || typeof row.segment !== 'object' || Array.isArray(row.segment)) return null;
      const segment = row.segment as Record<string, unknown>;
      if (segment.start_seconds !== candidate.segment.start_seconds || segment.end_seconds !== candidate.segment.end_seconds) return null;
    }
  }
  return row as MediaPreview;
}
