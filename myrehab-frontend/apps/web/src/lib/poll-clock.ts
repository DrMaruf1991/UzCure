/**
 * The server's clock, as this page may count it (independent audit OBS-01).
 *
 * A ClockAnchor pairs the server's stamp (server_time) with this page's
 * MONOTONIC clock, performance.now(), read when the request that carried the
 * stamp was SENT. The server wrote its time after that instant, so the
 * estimate `serverMs + (now - monotonicMs)` can only run ahead of the true
 * server time, by at most the round trip: response delay can only shorten a
 * countdown, never lengthen it. performance.now() does not move when the
 * wall clock is changed, so a clock adjustment adds nothing either.
 *
 * The anchor used to pair the earlier stamp with Date.now() at RECEIPT, so a
 * 20 s response added 20 s of budget and a backward clock change added more.
 * The poll (lib/use-job-poll.ts) takes the anchor; the deadline
 * (lib/generation-deadline.ts) and the elapsed clock read it.
 */
/* ASTRA-R5-02: the server wrote its stamp somewhere between SEND and RECEIPT,
   so its clock now lies within [stamp + (now - received), stamp + (now - sent)].
   Both bounds are kept: the upper bound gives a conservative countdown, and
   expiry is declared only when the LOWER bound is past the deadline. Each fresh
   answer replaces the bounds; an estimate is never carried across polls. */
export type ClockAnchor = { serverMs: number; monotonicMs: number; receivedMs?: number };

/** This page's monotonic clock in ms, or NaN where there is none (no countdown then). */
export function monotonicNow(): number {
  return typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Number.NaN;
}

/** Earliest and latest the server's clock can be now; null when no trustworthy estimate exists. */
export function anchorServerBounds(anchor: ClockAnchor | null, monotonicNowMs: number): { lower: number; upper: number } | null {
  if (!anchor || !Number.isFinite(anchor.serverMs) || !Number.isFinite(anchor.monotonicMs) || !Number.isFinite(monotonicNowMs)) return null;
  const upper = anchor.serverMs + Math.max(0, monotonicNowMs - anchor.monotonicMs);
  const received = anchor.receivedMs !== undefined && Number.isFinite(anchor.receivedMs) ? Math.max(anchor.receivedMs, anchor.monotonicMs) : anchor.monotonicMs;
  const lower = anchor.serverMs + Math.max(0, monotonicNowMs - received);
  return { lower, upper };
}

/** The server's time now at its latest possible value (the conservative countdown). */
export function anchorServerNow(anchor: ClockAnchor | null, monotonicNowMs: number): number | null {
  return anchorServerBounds(anchor, monotonicNowMs)?.upper ?? null;
}

/** The fresh answer's bounds replace the held ones, unless it cannot be fresh:
    its latest possible server time is earlier than the held earliest (a cached copy). */
export function nextAnchor(current: ClockAnchor | null, candidate: ClockAnchor, monotonicNowMs: number): ClockAnchor {
  if (!current) return candidate;
  const held = anchorServerBounds(current, monotonicNowMs);
  const fresh = anchorServerBounds(candidate, monotonicNowMs);
  if (held && fresh && fresh.upper < held.lower) return current;
  return candidate;
}
