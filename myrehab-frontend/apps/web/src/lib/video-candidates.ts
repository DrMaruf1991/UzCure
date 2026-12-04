export type VideoCandidateScope = { patientId: number; revision: number; exercisePath: string; jobId?: string; masterRevision?: string | null };
export type LegacyVideoCandidate = {
  candidate_id: string; registry_id: string; source_url: string; source_registry_id?: string;
  source_name?: string; shared_video_id?: number; source: string; association: string;
  clinical_review_state: 'UNREVIEWED'; license_state: 'UNVERIFIED'; state: 'QUARANTINED';
  source_page_url?: string; source_record_id?: string; source_version?: string | null;
  title?: string | null; mime?: 'video/mp4' | 'video/webm'; request_id?: string;
  content_sha256?: null; source_rights_format?: 'provider_metadata_may_contain_html';
  source_rights_metadata?: Record<string, unknown>;
};
export type ManagedVideoCandidate = {
  candidate_id: string; association_id: number; asset_id: string; content_sha256: string;
  content_type: 'video/mp4' | 'video/webm' | null; source_registry_id: string; source_exercise_version: number;
  association: 'reviewed_for_this_exercise' | 'pending_review_for_this_exercise' | 'reviewed_for_namesake_exercise';
  review_state: 'approved' | 'pending'; segment: { start_seconds: number; end_seconds: number } | null;
  preview_endpoint: string; state: 'QUARANTINED'; clinical_review_state: 'REVIEWED' | 'UNREVIEWED_FOR_THIS_EXERCISE';
  target_match: 'doctor_confirmation_required';
};
export type VideoCandidate = LegacyVideoCandidate | ManagedVideoCandidate;
export type LegacyVideoCandidates = {
  exercise_path: string; patient_id: number; edit_count: number; registry_id: string | null;
  state: 'CANDIDATES_AVAILABLE' | 'NOT_FOUND' | 'REGISTRY_UNAVAILABLE'; candidates: LegacyVideoCandidate[];
};
export type ManagedVideoCandidates = Omit<LegacyVideoCandidates, 'candidates' | 'registry_id'> & {
  master_revision: string | null; registry_id: string; candidates: ManagedVideoCandidate[];
};
export type VideoCandidates = LegacyVideoCandidates | ManagedVideoCandidates;

export function isManagedVideoCandidate(candidate: VideoCandidate): candidate is ManagedVideoCandidate {
  return 'preview_endpoint' in candidate;
}

function readManagedCandidates(data: Record<string, unknown>, scope: VideoCandidateScope): ManagedVideoCandidates | null {
  if (!scope.jobId || data.master_revision !== (scope.masterRevision ?? null)
    || !(data.master_revision === null || (typeof data.master_revision === 'string' && data.master_revision.length > 0))
    || typeof data.registry_id !== 'string' || !Array.isArray(data.candidates)) return null;
  const ids = new Set<string>();
  for (const value of data.candidates) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
    const row = value as Record<string, unknown>;
    if (typeof row.candidate_id !== 'string' || !/^[a-f0-9]{64}$/.test(row.candidate_id) || ids.has(row.candidate_id)
      || !Number.isSafeInteger(row.association_id) || Number(row.association_id) <= 0
      || !Number.isSafeInteger(row.source_exercise_version) || Number(row.source_exercise_version) <= 0
      || typeof row.asset_id !== 'string' || !/^[A-Za-z0-9-]{1,64}$/.test(row.asset_id)
      || typeof row.source_registry_id !== 'string' || !row.source_registry_id
      || typeof row.content_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(row.content_sha256)
      || !(row.content_type === null || row.content_type === 'video/mp4' || row.content_type === 'video/webm')
      || row.state !== 'QUARANTINED' || row.target_match !== 'doctor_confirmation_required'
      || row.preview_endpoint !== `/plans/jobs/${scope.jobId}/media/candidates/${row.candidate_id}/preview`
      || 'source_url' in row || 'preview_path' in row) return null;
    const own = row.association === 'reviewed_for_this_exercise';
    const pending = row.association === 'pending_review_for_this_exercise';
    if ((!own && !pending && row.association !== 'reviewed_for_namesake_exercise')
      || row.review_state !== (pending ? 'pending' : 'approved')
      || row.clinical_review_state !== (own ? 'REVIEWED' : 'UNREVIEWED_FOR_THIS_EXERCISE')) return null;
    if (row.segment !== null) {
      if (!row.segment || typeof row.segment !== 'object' || Array.isArray(row.segment)) return null;
      const segment = row.segment as Record<string, unknown>;
      if (typeof segment.start_seconds !== 'number' || !Number.isFinite(segment.start_seconds) || segment.start_seconds < 0
        || typeof segment.end_seconds !== 'number' || !Number.isFinite(segment.end_seconds) || segment.end_seconds <= segment.start_seconds) return null;
    }
    ids.add(row.candidate_id);
  }
  return data as ManagedVideoCandidates;
}

/** A discovery receipt is never a media binding or clinical approval. */
export function readVideoCandidates(value: unknown, scope: VideoCandidateScope): VideoCandidates | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const data = value as Record<string, unknown>;
  if (data.patient_id !== scope.patientId || data.edit_count !== scope.revision || data.exercise_path !== scope.exercisePath
    || !['CANDIDATES_AVAILABLE', 'NOT_FOUND', 'REGISTRY_UNAVAILABLE'].includes(String(data.state))
    || !(data.registry_id === null || typeof data.registry_id === 'string') || !Array.isArray(data.candidates)) return null;
  if ((data.state === 'CANDIDATES_AVAILABLE') !== (data.candidates.length > 0)) return null;
  if ('master_revision' in data) return readManagedCandidates(data, scope);
  const ids = new Set<string>();
  for (const candidate of data.candidates) {
    if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) return null;
    const row = candidate as Record<string, unknown>;
    if (typeof row.candidate_id !== 'string' || !row.candidate_id || ids.has(row.candidate_id)
      || typeof row.registry_id !== 'string' || row.registry_id !== data.registry_id
      || row.clinical_review_state !== 'UNREVIEWED' || row.license_state !== 'UNVERIFIED' || row.state !== 'QUARANTINED'
      || typeof row.source_url !== 'string'
      || (row.source_name !== undefined && typeof row.source_name !== 'string')
      || (row.source_registry_id !== undefined && typeof row.source_registry_id !== 'string')) return null;
    try { const url = new URL(row.source_url); if (url.protocol !== 'https:' || url.username || url.password) return null; } catch { return null; }
    if (row.source === 'wikimedia_commons') {
      if (!/^[a-f0-9]{24}$/.test(row.candidate_id) || row.association !== 'unreviewed_search_result'
        || typeof row.source_page_url !== 'string' || typeof row.source_record_id !== 'string' || !row.source_record_id
        || !(row.source_version === null || typeof row.source_version === 'string')
        || !(row.title === null || typeof row.title === 'string') || typeof row.source_name !== 'string'
        || !['video/mp4', 'video/webm'].includes(String(row.mime)) || row.content_sha256 !== null
        || typeof row.request_id !== 'string' || !row.request_id
        || row.source_rights_format !== 'provider_metadata_may_contain_html'
        || !row.source_rights_metadata || typeof row.source_rights_metadata !== 'object' || Array.isArray(row.source_rights_metadata)) return null;
      try {
        const media = new URL(row.source_url), page = new URL(row.source_page_url);
        if (media.hostname !== 'upload.wikimedia.org' || media.port
          || page.protocol !== 'https:' || page.hostname !== 'commons.wikimedia.org' || page.port
          || page.username || page.password || !page.pathname.startsWith('/wiki/File:')) return null;
      } catch { return null; }
    } else if (!row.registry_id || !['shared_exercise_library', 'shared_exercise_videos'].includes(String(row.source))
      || !['existing_registry_identity', 'unreviewed_maintained_identity', 'unreviewed_video_code', 'unreviewed_exact_name'].includes(String(row.association))) return null;
    ids.add(row.candidate_id);
  }
  if ((data.state === 'CANDIDATES_AVAILABLE') !== (data.candidates.length > 0)) return null;
  return data as LegacyVideoCandidates;
}
