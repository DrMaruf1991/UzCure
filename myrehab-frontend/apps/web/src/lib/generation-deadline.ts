/* THE GENERATION DEADLINE, AS THE SERVER OWNS IT (independent audit OBS-01).

   GET /plans/jobs/{id} carries generation_deadline_at: an absolute,
   timezone-aware instant persisted at submission. A claim or a retry never
   moves it, and the server expires a run that passes it with no clinical
   result (rec-engine api/schemas.py, infrastructure/job_deadline.py). The same
   read carries server_time, the server's clock when it answered; the poll
   keeps it as a ClockAnchor (lib/use-job-poll.ts).

   The screen only reads the deadline. Remaining time is the deadline minus the
   SERVER's clock, extrapolated from the anchor, so a wrong client clock, a slow
   response or a reconnect cannot restart or stretch it. Without a server clock
   no countdown is drawn from the client clock alone: only the deadline itself
   is stated. The limit is when the server stops the run; it never promises a
   plan. */
import { anchorServerBounds, type ClockAnchor } from "@/lib/poll-clock";

/* datetime.isoformat() of an aware datetime: always an offset (or Z). A value
   without one is not an instant, and parse_deadline refuses it too. */
const AWARE_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2})$/;

export type DeadlineState =
  /** The server stated no deadline (a record written before it existed). */
  | { kind: "absent" }
  /** A value is present but is not an absolute instant: said, never guessed. */
  | { kind: "unreadable" }
  /** The run has ended: its outcome speaks, not a clock. */
  | { kind: "settled" }
  /** Seconds left by the server's clock. `confirmed` is false while the last status read failed. */
  | { kind: "remaining"; seconds: number; deadline: string; confirmed: boolean }
  /** The server's clock is past the deadline; the server records how the run ended. */
  | { kind: "passed"; deadline: string; confirmed: boolean }
  /** The send/receive uncertainty straddles the deadline: the absolute deadline is stated, never "passed". */
  | { kind: "uncertain"; deadline: string; confirmed: boolean }
  /** No server clock yet: the deadline is stated, nothing is counted. */
  | { kind: "unanchored"; deadline: string; confirmed: boolean };

export function readDeadline(value: unknown): { ms: number; iso: string } | "absent" | "unreadable" {
  if (value === null || value === undefined) return "absent";
  if (typeof value !== "string" || !AWARE_INSTANT.test(value)) return "unreadable";
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? { ms, iso: value } : "unreadable";
}

/* `monotonicNowMs` is performance.now() (lib/poll-clock.ts monotonicNow),
   the same clock the anchor was taken on: never Date.now(). The anchor was
   taken when its request was SENT, so the estimate can only be later than the
   server's true time and the countdown only shorter (OBS-01). Without a
   trustworthy anchor or a monotonic clock, nothing is counted: the absolute
   deadline is stated instead. */
export function generationDeadlineState(
  job: { generation_deadline_at?: unknown },
  anchor: ClockAnchor | null,
  monotonicNowMs: number,
  { running, confirmed }: { running: boolean; confirmed: boolean },
): DeadlineState {
  if (!running) return { kind: "settled" };
  const deadline = readDeadline(job.generation_deadline_at);
  if (deadline === "absent") return { kind: "absent" };
  if (deadline === "unreadable") return { kind: "unreadable" };
  const bounds = anchorServerBounds(anchor, monotonicNowMs);
  if (bounds === null) return { kind: "unanchored", deadline: deadline.iso, confirmed };
  /* Expiry only from the EARLIEST possible server time (ASTRA-R5-02). */
  if (bounds.lower >= deadline.ms) return { kind: "passed", deadline: deadline.iso, confirmed };
  const seconds = Math.ceil((deadline.ms - bounds.upper) / 1000);
  return seconds > 0
    ? { kind: "remaining", seconds, deadline: deadline.iso, confirmed }
    : { kind: "uncertain", deadline: deadline.iso, confirmed };
}
