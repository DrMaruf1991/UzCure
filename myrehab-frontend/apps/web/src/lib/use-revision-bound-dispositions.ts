"use client";

import { useCallback, useState, type Dispatch, type SetStateAction } from "react";

export type FindingDisposition = { disposition: "acknowledged" | "amended" | "stopped" | null; note: string };
export type FindingDispositions = Record<string, FindingDisposition>;
export type DispositionSnapshot = { scope: string; values: FindingDispositions };
const EMPTY: FindingDispositions = Object.freeze({});

export function dispositionScope(jobId: string | null | undefined, revision: number | undefined): string {
  return JSON.stringify([jobId ?? null, revision ?? null]);
}

/** Reading another revision returns no decisions, in that same render. */
export function dispositionsFor(snapshot: DispositionSnapshot, scope: string): FindingDispositions {
  return snapshot.scope === scope ? snapshot.values : EMPTY;
}

/** Functional updates always start from this revision's decisions, never a stale map. */
export function updateDispositions(snapshot: DispositionSnapshot, scope: string, action: SetStateAction<FindingDispositions>): DispositionSnapshot {
  const current = dispositionsFor(snapshot, scope);
  return { scope, values: typeof action === "function" ? action(current) : action };
}

export function useRevisionBoundDispositions(jobId: string | null | undefined, revision: number | undefined): [FindingDispositions, Dispatch<SetStateAction<FindingDispositions>>] {
  const scope = dispositionScope(jobId, revision);
  const [snapshot, setSnapshot] = useState<DispositionSnapshot>(() => ({ scope, values: EMPTY }));
  // React's guarded prop-change adjustment retires the old map permanently;
  // even navigating back to an earlier revision requires a fresh review.
  if (snapshot.scope !== scope) setSnapshot({ scope, values: EMPTY });
  const setDispositions = useCallback<Dispatch<SetStateAction<FindingDispositions>>>((action) => {
    setSnapshot((current) => updateDispositions(current, scope, action));
  }, [scope]);
  return [dispositionsFor(snapshot, scope), setDispositions];
}
