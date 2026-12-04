import type { ClinicalStage } from '@/lib/job-contract';

/** Read only a complete, uniquely identified server list. Never synthesize events
 * from a job outcome, elapsed time, a call ledger, or the historical phase view. */
export function readClinicalStages(value: unknown): ClinicalStage[] | null {
  if (!Array.isArray(value) || value.length === 0) return null;
  const ids = new Set<string>();
  const states = new Set(['pending', 'active', 'done', 'failed', 'stopped', 'skipped']);
  const rows: ClinicalStage[] = [];
  for (const item of value) {
    if (!item || typeof item !== 'object' || typeof item.id !== 'string' || !item.id.trim() || ids.has(item.id) || !states.has(item.state)) return null;
    ids.add(item.id);
    rows.push({
      id: item.id,
      state: item.state,
      started_at: typeof item.started_at === 'string' ? item.started_at : null,
      completed_at: typeof item.completed_at === 'string' ? item.completed_at : null,
      ...('active_intervals' in item ? { active_intervals: Array.isArray(item.active_intervals) ? item.active_intervals.map((span: Record<string, unknown>) => ({ started_at: typeof span?.started_at === 'string' ? span.started_at : '', completed_at: span?.completed_at === null ? null : typeof span?.completed_at === 'string' ? span.completed_at : '', state: typeof span?.state === 'string' ? span.state : undefined })) : null } : {}),
      ...('timing_complete' in item ? { timing_complete: item.timing_complete === true } : {}),
      ...('active_seconds' in item ? { active_seconds: typeof item.active_seconds === 'number' ? item.active_seconds : null } : {}),
      label_key: typeof item.label_key === 'string' ? item.label_key : null,
      label_default: typeof item.label_default === 'string' ? item.label_default : null,
    });
  }
  return rows;
}

/* THE STAGES THIS BUILD WORDS ITSELF. Their words live in the locale files
   (`prog.stage.<id>`, `prog.stage.caption`, `prog.stage.skipped`), like every
   other sentence on the screen; a four-language copy table inside this module
   was the exception the four-language certification could not see (FE-8). */
const NAMED_STAGES: ReadonlySet<string> = new Set([
  'prepare_case',
  'assess_patient_context',
  'check_readiness',
  'retrieve_evidence',
  'match_exercises',
  'author_grounded_rehabilitation_plan',
  // single_llm experiment (engine generation_strategy.py): its one generative request.
  'author_complete_plan_single_request',
  'validate_prescriptions',
  'verify_complete_artifact',
  'repair_rejected_artifact_paths',
  'recheck_repaired_artifact_paths',
  'bind_demonstrations',
  'prepare_review',
]);
type Translate = (key: string, fallback?: string) => string;
const PHASE_GROUPS = {
  understanding: ['prepare_case', 'assess_patient_context', 'check_readiness'],
  constructing: ['retrieve_evidence', 'match_exercises', 'author_grounded_rehabilitation_plan', 'validate_prescriptions'],
  verifying: ['verify_complete_artifact', 'bind_demonstrations', 'prepare_review'],
};

/** Wall spans use durable clinical boundaries, not sums of provider requests.
 * A parent verification interval may contain repair intervals: count it once.
 * Historical call-only records cannot establish a full clinical wall duration. */
export type ClinicalSpanTiming = {
  state: 'unknown' | 'pending' | 'running' | 'complete' | 'failed';
  seconds: number | null;
  runningSince: string | null;
};

/** The wall time of a set of durable stage rows: the union of their active
 * intervals when the record carries them, else first start to last end. An
 * open row ends at the run's terminal time (an accepted cancellation, a stop),
 * never at a provider's own clock; while `running` it is a clock from its start. */
function spanTiming(entries: readonly ClinicalStage[], terminalAt: string | null, running: boolean): ClinicalSpanTiming {
  const unknown: ClinicalSpanTiming = { state: 'unknown', seconds: null, runningSince: null };
  const started = entries.filter(row => row.started_at || !['pending', 'skipped'].includes(row.state));
  if (!started.length) return { ...unknown, state: 'pending' };
  // New durable interval projections are authoritative. Never turn an
  // incomplete interval record back into a misleading min/max wall span.
  if (entries.some(row => row.active_intervals !== undefined || row.timing_complete !== undefined)) {
    if (started.some(row => row.timing_complete !== true || !row.active_intervals?.length)) return unknown;
    const intervals: [number, number][] = [];
    for (const row of started) for (const span of row.active_intervals!) {
      const start = Date.parse(span.started_at);
      const end = span.completed_at === null ? Infinity : Date.parse(span.completed_at);
      if (!Number.isFinite(start) || Number.isNaN(end) || end < start || (end === Infinity && (!running || span.state !== 'active'))) return unknown;
      intervals.push([start, end]);
    }
    intervals.sort((left, right) => left[0] - right[0]);
    const union: [number, number][] = [];
    for (const interval of intervals) {
      const previous = union.at(-1);
      if (previous && interval[0] <= previous[1]) previous[1] = Math.max(previous[1], interval[1]);
      else union.push([...interval]);
    }
    const open = union.at(-1)?.[1] === Infinity ? union.pop() : null;
    const seconds = union.reduce((total, [start, end]) => total + (end - start) / 1000, 0);
    return { state: open ? 'running' : entries.some(row => ['failed', 'stopped'].includes(row.state)) ? 'failed' : 'complete',
      seconds, runningSince: open ? new Date(open[0]).toISOString() : null };
  }
  const starts = started.map(row => Date.parse(row.started_at ?? ''));
  if (starts.some(value => !Number.isFinite(value))) return unknown;
  const beginning = Math.min(...starts);
  let ending = beginning;
  let open = false;
  for (const row of started) {
    const start = Date.parse(row.started_at!);
    if (row.completed_at) {
      const end = Date.parse(row.completed_at);
      if (!Number.isFinite(end) || end < start) return unknown;
      ending = Math.max(ending, end);
    } else if (row.state === 'done') return unknown;
    else open = true;
  }
  if (open && running) return { state: 'running', seconds: 0, runningSince: new Date(beginning).toISOString() };
  if (open) {
    const end = Date.parse(terminalAt ?? '');
    if (!Number.isFinite(end) || end < ending || end < Math.max(...starts)) return unknown;
    ending = end;
  }
  return { state: entries.some(row => ['failed', 'stopped'].includes(row.state)) ? 'failed' : 'complete', seconds: (ending - beginning) / 1000, runningSince: null };
}

/** Wall spans use durable clinical boundaries, not sums of provider requests.
 * A parent verification interval may contain repair intervals: count it once.
 * Historical call-only records cannot establish a full clinical wall duration. */
export function clinicalPhaseTimings(stages: readonly ClinicalStage[] | null, terminalAt: string | null, running: boolean) {
  const rows = new Map((stages ?? []).map(stage => [stage.id, stage]));
  return (['understanding', 'constructing', 'verifying'] as const).map(phase => {
    if (!stages || PHASE_GROUPS[phase].some(id => !rows.has(id))) return { phase, state: 'unknown' as const, seconds: null, runningSince: null };
    const ids = [...PHASE_GROUPS[phase], ...(phase === 'verifying' ? ['repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths'] : [])];
    return { phase, ...spanTiming(ids.flatMap(id => rows.has(id) ? [rows.get(id)!] : []), terminalAt, running) };
  });
}

/** One stage's time, by the same rules as its phase: a stage that stopped
 * (cancelled, failed, held) ends at the run's terminal time. `running` is true
 * only for the stage the screen shows as running now: a previous attempt's
 * open row is never a live clock. */
export function clinicalStageTiming(stage: ClinicalStage, terminalAt: string | null, running: boolean): ClinicalSpanTiming {
  if (stage.state === 'done' && typeof stage.active_seconds === 'number') return { state: 'complete', seconds: stage.active_seconds, runningSince: null };
  return spanTiming([stage], terminalAt, running);
}

/** The locale key a named stage is worded by. */
export function clinicalStageKey(id: string): string {
  return `prog.stage.${id}`;
}
export function clinicalStageLabel(stage: { id: string; label_default?: string | null }, t: Translate): string {
  const own = stage.label_default ?? stage.id.replaceAll('_', ' ');
  return NAMED_STAGES.has(stage.id) ? t(clinicalStageKey(stage.id), own) || own : own;
}
/** This build words the stage itself (`prog.stage.<id>`), rather than printing the server's label. */
export function clinicalStageNamed(id: string): boolean {
  return NAMED_STAGES.has(id);
}
export function clinicalStageCaption(t: Translate): string {
  return t('prog.stage.caption', 'stages completed');
}

export function clinicalStageSkipped(t: Translate): string {
  return t('prog.stage.skipped', 'not performed');
}


/** Three explanatory groups project the same durable events as the dial.
 * A retry's coarse progress_step can replay earlier work; it must not overwrite
 * completed clinical events or manufacture an active group. */
export function clinicalPhaseStates(stages: readonly ClinicalStage[] | null): Record<string, string> | null {
  if (!stages) return null;
  const groups = { understanding: [...PHASE_GROUPS.understanding], constructing: [...PHASE_GROUPS.constructing], verifying: [...PHASE_GROUPS.verifying] };
  const rows = new Map(stages.map(stage => [stage.id, stage]));
  if (Object.values(groups).flat().some(id => !rows.has(id))) return null;
  // Repairs are optional durable events, still inside the verification group.
  // Never require them on historical/no-repair runs or manufacture new stages.
  for (const id of ['repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths']) {
    const row = rows.get(id);
    if (row && !(row.state === 'skipped' && !row.started_at)) groups.verifying.push(id);
  }
  /* The single_llm experiment's one request (engine generation_strategy.py) is an
     optional durable event inside the constructing group, like a repair inside
     verifying: present only on a job that ran it. */
  const single = rows.get('author_complete_plan_single_request');
  if (single && !(single.state === 'skipped' && !single.started_at)) groups.constructing.push('author_complete_plan_single_request');
  return Object.fromEntries(Object.entries(groups).map(([phase, allIds]) => {
    /* A stage the run did not perform (`skipped`, never started: the server's own
       "not performed") neither completes nor blocks its group; a group of nothing
       but such stages is itself not performed. */
    const ids = allIds.filter(id => !(rows.get(id)!.state === 'skipped' && !rows.get(id)!.started_at));
    if (!ids.length) return [phase, 'skipped'];
    const states = ids.map(id => rows.get(id)!.state);
    return [phase, states.every(state => state === 'done') ? 'done'
      : states.includes('active') ? 'active' : states.includes('failed') || states.includes('stopped') || ids.some(id => rows.get(id)!.state === 'skipped' && Boolean(rows.get(id)!.started_at)) ? 'stopped' : 'pending'];
  }));
}
