"use client";
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/uz/primitives';
import { apiFetch } from '@/lib/api';
import { useLanguage } from '@/lib/i18n';
import { isManagedVideoCandidate, readVideoCandidates, type VideoCandidate, type VideoCandidates, type VideoCandidateScope } from '@/lib/video-candidates';
import { MANAGED_VIDEO_COPY } from '@/lib/managed-video-copy';

export function ExerciseVideoCandidates({ scope, disabled, onPreview }: {
  scope: VideoCandidateScope & { jobId: string }; disabled: boolean; onPreview: (candidate: VideoCandidate) => void;
}) {
  const { t, lang } = useLanguage();
  const copy = MANAGED_VIDEO_COPY[lang];
  const [received, setReceipt] = useState<VideoCandidates | null>(null);
  // A response cannot outlive the exact row/revision that requested it.
  const receipt = received ? readVideoCandidates(received, scope) : null;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), [scope.jobId, scope.patientId, scope.revision, scope.masterRevision, scope.exercisePath]);
  const discover = async () => {
    request.current?.abort();
    const controller = new AbortController(); request.current = controller;
    setLoading(true); setError(''); setReceipt(null);
    const query = new URLSearchParams({ exercise_path: scope.exercisePath, expected_patient_id: String(scope.patientId), expected_edit_count: String(scope.revision) });
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(scope.jobId)}/media/candidates?${query}`, { signal: controller.signal });
      if (response.status === 409) { setError(t('planVideoPlanChanged')); return; }
      if (!response.ok) throw new Error('candidate_lookup');
      const parsed = readVideoCandidates(await response.json(), scope);
      if (!parsed) throw new Error('candidate_binding');
      if (!controller.signal.aborted) setReceipt(parsed);
    } catch {
      if (!controller.signal.aborted) setError(t('planVideoCandidatesFailed'));
    } finally { if (!controller.signal.aborted) setLoading(false); }
  };
  return <span className="grid min-w-0 gap-2" data-media-candidates="" aria-busy={loading}>
    <Button className="h-auto min-h-10 max-w-full justify-start whitespace-normal text-left" data-media-discover="" disabled={disabled || loading} onClick={() => void discover()} size="sm" variant="ghost">{t('planVideoFindCandidates')}</Button>
    {error ? <span role="alert" className="text-paragraph-xs text-danger">{error}</span> : null}
    {receipt && receipt.state !== 'CANDIDATES_AVAILABLE' ? <span role="status" data-media-candidates-empty={receipt.state} className="text-paragraph-xs text-muted-foreground">{t(receipt.state === 'REGISTRY_UNAVAILABLE' ? 'planVideoCandidatesUnavailable' : 'planVideoCandidatesEmpty')}</span> : null}
    {receipt?.state === 'CANDIDATES_AVAILABLE' ? <span className="grid min-w-0 gap-2" data-media-candidate-list="">
      <span className="text-paragraph-xs text-muted-foreground">{'master_revision' in receipt ? copy.review : t('planVideoCandidatesUnreviewed')}</span>
      {receipt.candidates.map(candidate => {
        const managed = isManagedVideoCandidate(candidate);
        return <span key={candidate.candidate_id} className="grid min-w-0 gap-1 border-t border-line py-2" data-media-candidate={candidate.candidate_id}>
          <span className="text-paragraph-sm font-medium [overflow-wrap:anywhere]">{managed ? candidate.review_state === 'pending' ? copy.pending : candidate.association === 'reviewed_for_this_exercise' ? copy.own : copy.other : candidate.source_name || candidate.source_registry_id || t('planVideoCandidateSource')}</span>
          {managed ? <>
            <span className="text-paragraph-xs text-muted-foreground [overflow-wrap:anywhere]">{copy.reference}: {candidate.source_registry_id}</span>
            {candidate.segment ? <span className="text-paragraph-xs text-muted-foreground" data-media-candidate-segment="">{copy.segment}: {candidate.segment.start_seconds}–{candidate.segment.end_seconds} {copy.seconds}</span> : null}
          </> : <>
            <span className="text-paragraph-xs text-muted-foreground [overflow-wrap:anywhere]">{new URL(candidate.source_url).hostname}</span>
            {candidate.source === 'wikimedia_commons' && candidate.source_page_url ? <a data-media-candidate-source-page="" className="text-paragraph-xs underline [overflow-wrap:anywhere]" href={candidate.source_page_url} target="_blank" rel="noopener noreferrer">{t('planVideoCandidateSourcePage')}</a> : null}
          </>}
          <Button className="h-auto min-h-10 max-w-full justify-start whitespace-normal text-left" data-media-candidate-preview="" disabled={disabled || loading || (managed && candidate.review_state === 'pending')} onClick={() => onPreview(candidate)} size="sm" variant="secondary">{t('planVideoPreviewCandidate')}</Button>
        </span>;
      })}
    </span> : null}
  </span>;
}
