"use client";

import { useCallback, useState, type Dispatch, type SetStateAction } from 'react';
import { planPresentation } from './plan-presentation';

/** Invalidation only. This never infers a clinical decision or replaces the
 * authoritative current review. Without a master, any changed payload retires
 * local answers rather than attempting a client-side clinical equivalence test. */
export function reviewDecisionScope(job: { job_id: string; patient_id?: number | null; edit_count?: number;
  result?: Record<string, unknown> | null; review?: unknown } | null): string {
  const master = job?.result ? planPresentation(job.result)?.master_revision : null;
  return JSON.stringify([job?.job_id ?? null, job?.patient_id ?? null, job?.edit_count ?? null,
    master ?? job?.result ?? null, decisionIdentity(job?.review)]);
}

/* LANGUAGE-INDEPENDENT (Astra R9, live 07839c4d): the review read carries the reader's translated texts, so
   scoping by the whole `review` gave one revision a scope per language and a language switch erased the
   doctor's unsaved decisions. The scope is the document's identity: the review revision, per decision the
   identity the server keys the answer by, and every readiness requirement the approval request itself answers
   (resolution "approval_request": the critical acknowledgement, finding dispositions; ids only, never words). */
type DecisionLike = { id?: unknown; code?: unknown; revision?: unknown; finding_ids?: unknown };
type BlockerLike = { reason?: unknown; details?: unknown; resolution?: unknown };
function decisionIdentity(review: unknown): unknown {
  if (!review || typeof review !== 'object') return review ?? null;
  const { revision, decision_queue: queue, readiness } = review as {
    revision?: unknown; decision_queue?: unknown; readiness?: { blockers?: unknown } | null };
  const decisions = Array.isArray(queue)
    ? queue.map((row: DecisionLike) => [row?.id ?? null, row?.code ?? null, row?.revision ?? null, row?.finding_ids ?? null])
    : null;
  const answered = Array.isArray(readiness?.blockers)
    ? readiness.blockers.filter((row: BlockerLike) => row?.resolution === 'approval_request')
      .map((row: BlockerLike) => [row?.reason ?? null, row?.details ?? null])
    : [];
  return [revision ?? null, decisions, answered];
}

export type ReviewDraft<T> = { scope: string; value: T };
export function updateReviewDraft<T>(current: ReviewDraft<T>, scope: string, action: SetStateAction<T>): ReviewDraft<T> {
  // An async callback belonging to a retired document cannot resurrect it.
  if (current.scope !== scope) return current;
  return { scope, value: typeof action === 'function' ? (action as (prior: T) => T)(current.value) : action };
}

/** Scope changes are visible in this render, before an approval handler or
 * child effect can observe a previous document's acknowledgment/dispositions. */
export function useReviewDecisionDraft<T>(scope: string, initial: T): [T, Dispatch<SetStateAction<T>>] {
  const [draft, setDraft] = useState<ReviewDraft<T>>(() => ({ scope, value: initial }));
  if (draft.scope !== scope) setDraft({ scope, value: initial });
  const setValue = useCallback<Dispatch<SetStateAction<T>>>((action) => {
    setDraft(current => updateReviewDraft(current, scope, action));
  }, [scope]);
  return [draft.scope === scope ? draft.value : initial, setValue];
}
