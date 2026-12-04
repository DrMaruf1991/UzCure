"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";
import { readJobRecord, type JobRecord } from "@/lib/job-contract";
import type { PlanReviewReadSequence } from './plan-review-read';

export type RevisionReadTarget = { jobId: string; previousRevision: number; expectedRevision?: number; patientId?: number | null };

/** Read back an accepted edit; a response from an older revision is not confirmation.
 * A newer revision is safe to show, but must be reviewed afresh by the clinician. */
export async function readPlanRevision(target: RevisionReadTarget, signal: AbortSignal): Promise<JobRecord> {
  const response = await apiFetch(`/plans/jobs/${encodeURIComponent(target.jobId)}`, { signal });
  if (!response.ok) throw new Error("revision_read_failed");
  /* The one job decoder (lib/job-contract readJobRecord), at the revision this edit must have produced. */
  const record = readJobRecord(await response.json(), target.jobId, target.patientId ?? null, {
    minRevision: Math.max(target.previousRevision + 1, target.expectedRevision ?? 0),
    requireResult: true,
  });
  if (!record) throw new Error("revision_not_confirmed");
  return record;
}

/** Retry performs GET only. Failed confirmation never repeats the accepted POST. */
export function usePlanRevisionReadback(jobId: string, onConfirmed: (record: JobRecord) => void, authority?: PlanReviewReadSequence) {
  const [state, setState] = useState<"idle" | "reading" | "failed">("idle");
  const target = useRef<RevisionReadTarget | null>(null);
  const active = useRef<AbortController | null>(null);
  const sequence = useRef(0);
  const callback = useRef(onConfirmed);
  useEffect(() => { callback.current = onConfirmed; }, [onConfirmed]);
  useEffect(() => () => {
    sequence.current += 1;
    active.current?.abort();
    target.current = null;
  }, [jobId]);

  const retry = useCallback(async () => {
    const wanted = target.current;
    if (!wanted || wanted.jobId !== jobId) return;
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    const request = ++sequence.current;
    const authorityTicket = authority?.begin();
    setState("reading");
    try {
      const record = await readPlanRevision(wanted, controller.signal);
      if (controller.signal.aborted || request !== sequence.current) return;
      if (authorityTicket !== undefined && !authority!.current(authorityTicket)) {
        // A later reader is not proof that the accepted edit was confirmed.
        // Keep its target and quarantine until an explicit current GET succeeds.
        setState("failed");
        return;
      }
      callback.current(record);
      target.current = null;
      setState("idle");
    } catch {
      if (!controller.signal.aborted && request === sequence.current) {
        setState("failed");
      }
    }
  }, [jobId, authority]);

  const begin = useCallback((previousRevision: number, expectedRevision?: number, patientId?: number | null) => {
    target.current = { jobId, previousRevision, expectedRevision, patientId };
    void retry();
  }, [jobId, retry]);

  return { pending: state !== "idle", state, begin, retry };
}
