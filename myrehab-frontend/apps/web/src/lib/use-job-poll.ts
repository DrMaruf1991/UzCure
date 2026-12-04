"use client";

/**
 * The one reader of GET /plans/jobs/{id} while a screen watches a job.
 *
 * One request in flight, never two. The next read waits the server's
 * `poll_after_ms` (C3); after a failure it backs off 2, 4, 8, 16, 32 s up to
 * 60 s and never sooner than `Retry-After`. Nothing is asked while the tab is
 * hidden; returning to the tab, and the network coming back, ask at once
 * unless a server-requested delay is still in force.
 * Leaving the screen aborts the request in flight. A body that names another
 * job or patient is refused rather than painted.
 *
 * `cache: "default"` (apiFetch's default since S12) lets Chrome keep the
 * record and revalidate it with If-None-Match against C3's weak ETag
 * (`Cache-Control: private, no-cache`), and reuse the CORS preflight for
 * Access-Control-Max-Age. A request-side no-store disabled both: proven on
 * staging 2026-10-11 (staging-probes/S12), the cause of 13,224 OPTIONS
 * against 24,538 GETs in 14 days (review-frontend §3.3).
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "@/lib/api";
import { readJobRecord, type JobRecord } from "@/lib/job-contract";
import { nextAnchor, monotonicNow, type ClockAnchor } from "@/lib/poll-clock";

export type PollRead = { kind: "ok" } | { kind: "unreadable" } | { kind: "refused"; status: number | "identity" };
/** Server time paired with the monotonic time its request was sent (lib/poll-clock.ts, OBS-01). */
export type { ClockAnchor };

/** The server answered and will keep answering the same. 429 and 5xx are not here. */
const DEFINITIVE = new Set([401, 403, 404, 410]);
export const DEFAULT_POLL_MS = 2000;
const MAX_BACKOFF_MS = 60_000;

/** `Retry-After` as seconds or an HTTP date, in ms from now; null when absent or unreadable. */
export function retryAfterMs(header: string | null, now = Date.now()): number | null {
  if (!header) return null;
  const seconds = Number(header);
  if (Number.isFinite(seconds)) return Math.max(0, seconds * 1000);
  const at = Date.parse(header);
  return Number.isFinite(at) ? Math.max(0, at - now) : null;
}

/** Older API throttles carry their delay in JSON rather than an exposed header. */
export async function responseRetryAfterMs(response: Response): Promise<number | null> {
  const header = retryAfterMs(response.headers.get("Retry-After"));
  try {
    const body = await response.clone().json() as { retry_after_seconds?: unknown };
    const seconds = body.retry_after_seconds;
    const fromBody = typeof seconds === "number" && Number.isFinite(seconds) && seconds >= 0
      ? seconds * 1000 : null;
    return header === null ? fromBody : Math.max(header, fromBody ?? 0);
  } catch {
    return header;
  }
}

/** The server's hint after a record; after the n-th failure 2^(n-1) × 2 s, capped, never under Retry-After. */
export function nextDelayMs(failures: number, pollAfterMs: number | null | undefined, retryAfter: number | null): number {
  if (failures <= 0) return pollAfterMs && pollAfterMs > 0 ? pollAfterMs : DEFAULT_POLL_MS;
  return Math.max(Math.min(MAX_BACKOFF_MS, DEFAULT_POLL_MS * 2 ** (failures - 1)), retryAfter ?? 0);
}

/** A wait that ends early, and quietly, when the signal aborts. */
function pause(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal?.removeEventListener("abort", done);
      resolve();
    }
    signal?.addEventListener("abort", done, { once: true });
  });
}

/**
 * ONE READ OF A RECORD THAT A THROTTLE OR A DROPPED CONNECTION DOES NOT END
 * (N8 / UA-6 / H2-4.3). A 429, a 5xx or a network failure is asked again after
 * the same backoff the poll uses (2, 4, 8 … s, at most 60 s, never sooner than
 * Retry-After); every other answer is returned as it is, for the caller to
 * read as final. The review screen used to retry three times and then show the
 * throttle as a final failure, and its network-error branch slept and retried
 * with no check that the screen still existed, so a doctor who had navigated
 * away kept polling. Nothing is asked once `signal` aborts; null then.
 */
export async function readUntilAnswered(
  fetchOnce: (signal: AbortSignal | undefined) => Promise<Response>,
  {
    signal,
    sleep = pause,
    onRetry,
  }: { signal?: AbortSignal; sleep?: (ms: number, signal?: AbortSignal) => Promise<void>; onRetry?: (failures: number) => void } = {},
): Promise<Response | null> {
  let failures = 0;
  for (;;) {
    if (signal?.aborted) return null;
    let delay: number;
    try {
      const response = await fetchOnce(signal);
      if (signal?.aborted) return null;
      if (response.status !== 429 && response.status < 500) return response;
      failures += 1;
      delay = nextDelayMs(failures, null, await responseRetryAfterMs(response));
    } catch {
      if (signal?.aborted) return null;
      failures += 1;
      delay = nextDelayMs(failures, null, null);
    }
    onRetry?.(failures);
    await sleep(delay, signal);
  }
}

export function useJobPoll(
  jobId: string,
  options: {
    initial?: JobRecord | null;
    patientId?: number | null;
    until: (job: JobRecord) => boolean;
    /** False: nothing is asked (a screen that polls only in one state). */
    enabled?: boolean;
  },
) {
  const [job, setJob] = useState<JobRecord | null>(options.initial ?? null);
  const [read, setRead] = useState<PollRead>({ kind: "ok" });
  const [anchor, setAnchor] = useState<ClockAnchor | null>(null);
  const [generation, setGeneration] = useState(0);
  const untilRef = useRef(options.until);
  useEffect(() => {
    untilRef.current = options.until;
  }, [options.until]);
  /* The record the screen already read. Only the first run may use it in
     place of a read; a refresh always asks the server. */
  const initialRef = useRef(options.initial ?? null);
  const stampRef = useRef<string | null>(null);
  const anchorRef = useRef<ClockAnchor | null>(null);
  /* The highest revision (edit_count) this poll has adopted, the initial record's included. */
  const revisionRef = useRef<number | null>(typeof options.initial?.edit_count === "number" ? options.initial.edit_count : null);
  const revisionJobRef = useRef(jobId);
  const patientId = options.patientId ?? null;
  const enabled = options.enabled ?? true;

  useEffect(() => {
    if (!enabled || !jobId) return;
    if (revisionJobRef.current !== jobId) {
      revisionRef.current = null;
      revisionJobRef.current = jobId;
    }
    let stopped = false;
    let inFlight = false;
    let failures = 0;
    let retryNotBefore = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | null = null;

    const schedule = (ms: number) => {
      clearTimeout(timer);
      if (!stopped && !document.hidden) timer = setTimeout(() => void tick(), ms);
    };
    const tick = async () => {
      if (stopped || inFlight || document.hidden) return;
      inFlight = true;
      controller = new AbortController();
      let delay = DEFAULT_POLL_MS;
      /* Taken BEFORE the request: the server's stamp is later than this. */
      const sentAt = monotonicNow();
      try {
        /* Until the server's clock is known from this page's own exchange, the
           HTTP cache is bypassed: a revalidated (304) body carries the
           server_time of whenever it was first stored, which would anchor the
           countdown in the past and overstate it. */
        const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}`, { signal: controller.signal, cache: anchorRef.current ? "default" : "reload" });
        if (stopped) return;
        if (!response.ok) {
          if (DEFINITIVE.has(response.status)) {
            stopped = true;
            setRead({ kind: "refused", status: response.status });
            return;
          }
          failures += 1;
          setRead({ kind: "unreadable" });
          const retryAfter = await responseRetryAfterMs(response);
          if (retryAfter !== null) retryNotBefore = Date.now() + retryAfter;
          delay = nextDelayMs(failures, null, retryAfter);
        } else {
          /* A read older than the revision already adopted is a stale copy
             (a cache or a lagging replica): never shown, asked again. */
          const body: unknown = await response.json();
          if (stopped) return;
          const stale = revisionRef.current !== null && readJobRecord(body, jobId, patientId) !== null && readJobRecord(body, jobId, patientId, { minRevision: revisionRef.current }) === null;
          if (stale) throw new Error("stale_revision");
          const record = readJobRecord(body, jobId, patientId);
          if (!record) {
            stopped = true;
            setRead({ kind: "refused", status: "identity" });
            return;
          }
          failures = 0;
          retryNotBefore = 0;
          /* A revalidated (304) body is the stored one, with the stored
             server_time: re-anchoring on it would move the clock back. */
          const stamp = record.server_time ?? response.headers.get("Date");
          if (stamp && stamp !== stampRef.current && Number.isFinite(Date.parse(stamp)) && Number.isFinite(sentAt)) {
            stampRef.current = stamp;
            /* Send/receive bounds of this answer replace the held ones
               (ASTRA-R5-02); a copy that cannot be fresh is ignored. */
            const receivedAt = monotonicNow();
            const next = nextAnchor(anchorRef.current, { serverMs: Date.parse(stamp), monotonicMs: sentAt, receivedMs: receivedAt }, receivedAt);
            if (next !== anchorRef.current) {
              anchorRef.current = next;
              setAnchor(next);
            }
          }
          setRead({ kind: "ok" });
          if (typeof record.edit_count === "number") revisionRef.current = Math.max(revisionRef.current ?? 0, record.edit_count);
          setJob(record);
          if (untilRef.current(record)) {
            stopped = true;
            return;
          }
          delay = nextDelayMs(0, record.poll_after_ms, null);
        }
      } catch {
        if (stopped) return;
        failures += 1;
        setRead({ kind: "unreadable" });
        delay = nextDelayMs(failures, null, null);
      } finally {
        inFlight = false;
      }
      schedule(delay);
    };
    const wake = () => {
      if (document.hidden || stopped) return;
      clearTimeout(timer);
      if (retryNotBefore > Date.now()) return schedule(retryNotBefore - Date.now());
      void tick();
    };

    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    const first = initialRef.current;
    initialRef.current = null;
    if (first && untilRef.current(first)) stopped = true;
    else if (first) schedule(nextDelayMs(0, first.poll_after_ms, null));
    else void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller?.abort();
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
    };
  }, [jobId, patientId, generation, enabled]);

  /** Read again now: after a cancel or a retry the record is what changed. */
  const refresh = useCallback(() => setGeneration((n) => n + 1), []);
  return { job, read, anchor, refresh };
}
