/**
 * The three phases the server puts on every job record, for a fixture.
 *
 * The v2 engine publishes `JobStatusResponse.phases` on every read
 * (rehab-generation-engine-v2 app/features/plan_generation/domain/progress_steps.py
 * `phases_for`, called by routes.py for every job status). The screen draws
 * the phase states from those rows and from nothing else (FE-8 removed the
 * client's own inference from `progress_step`), so a fixture that wants a phase
 * drawn must carry the rows the server would send.
 *
 * This is `phases_for(step, status, timeline=())` transcribed. It is pinned to
 * the server's own function by e2e/progression-phase-contract.spec.ts, which
 * executes the v2 engine's Python and compares every step and status the
 * engine declares (PROGRESS_STEPS, JOB_STATUSES): a change on the
 * server turns that spec red instead of letting fixtures drift.
 *
 * `finished` names phases whose recorded calls all completed (the timeline's
 * part the screen needs): a held or cancelled run counts the phase it stopped
 * in as done only then.
 */
import { CANDIDATE_PHASE_OF_STEP } from '../../src/components/uz/progression-phases';

export const SERVER_PHASE_ORDER = ['understanding', 'constructing', 'verifying'] as const;

const SUCCEEDED = new Set(['succeeded', 'approving', 'approved', 'rejected']);
const HALTED = new Set(['needs_clinician_input', 'cancelled']);

export type ServerPhaseWireRow = {
  id: (typeof SERVER_PHASE_ORDER)[number];
  state: 'pending' | 'active' | 'done' | 'failed' | 'skipped';
  started_at: string | null;
  completed_at: string | null;
};

export function serverPhases(
  step: string | null | undefined,
  status: string | null | undefined,
  options: { furthest?: (typeof SERVER_PHASE_ORDER)[number]; finished?: readonly string[] } = {},
): ServerPhaseWireRow[] {
  const stepped = CANDIDATE_PHASE_OF_STEP[(step ?? '').trim()] ?? null;
  const furthest = options.furthest ? SERVER_PHASE_ORDER.indexOf(options.furthest) : -1;
  const at = Math.max(furthest, stepped ? SERVER_PHASE_ORDER.indexOf(stepped) : -1);
  const settled = (status ?? '').trim();
  const finished = new Set(options.finished ?? []);
  return SERVER_PHASE_ORDER.map((id, index) => {
    let state: ServerPhaseWireRow['state'] = 'pending';
    if (SUCCEEDED.has(settled) || index < at || (index === at && HALTED.has(settled) && finished.has(id))) state = 'done';
    else if (settled === 'failed') state = index === at ? 'failed' : 'skipped';
    else if (index === at && !HALTED.has(settled)) state = 'active';
    return { id, state, started_at: null, completed_at: null };
  });
}

/** A record with the server's phases attached, as GET /plans/jobs/{id} returns it. */
export function withServerPhases<T extends { progress_step?: string | null; status?: string | null }>(record: T): T & { phases: ServerPhaseWireRow[] } {
  return { ...record, phases: serverPhases(record.progress_step, record.status) };
}

/** A record exactly as the server serves it: the phases the server computes
    from the record's step and status at the moment of the read, unless the
    fixture states its own. A mock that mutates `progress_step` between polls
    serves the phases of the step it now holds, as phases_for does. */
export function asServed<T>(record: T): T {
  if (!record || typeof record !== 'object' || Array.isArray(record)) return record;
  const row = record as Record<string, unknown>;
  if (row.phases !== undefined || typeof row.status !== 'string') return record;
  return { ...row, phases: serverPhases(row.progress_step as string | null | undefined, row.status) } as T;
}
