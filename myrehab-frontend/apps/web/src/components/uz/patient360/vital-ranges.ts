/** Pure logic of the normal-ranges editor (kept free of React and imports so a node script can test it). */
export const RANGE_VITALS = ['systolic_bp', 'diastolic_bp', 'heart_rate', 'spo2', 'respiratory_rate', 'temperature', 'blood_glucose'] as const;
export type RangeDraft = Record<string, { low: string; high: string }>;
type Row = { field: string; version?: number | null; field_state: string; value: unknown };

/** The current clinician statement, even a cleared one (not_recorded keeps its version; a save must name it). */
export function findStatement<T extends Row>(record: T[], isRecordedValue: (row: T) => boolean): T | null {
  return record.find((row) => row.field === 'vital_ranges' && row.version != null && !isRecordedValue(row)) ?? null;
}

export function prefill(statement: Row | null): RangeDraft {
  const saved = statement?.value && typeof statement.value === 'object' ? (statement.value as Record<string, { low?: number | null; high?: number | null } | null>) : {};
  return Object.fromEntries(RANGE_VITALS.map((v) => [v, { low: saved[v]?.low != null ? String(saved[v]?.low) : '', high: saved[v]?.high != null ? String(saved[v]?.high) : '' }]));
}

export function parseLimit(text: string): number | null | 'bad' {
  const clean = text.trim().replace(',', '.');
  if (clean === '') return null;
  const n = Number(clean);
  return Number.isFinite(n) && n >= 0 ? n : 'bad';
}

export type SavePlan =
  | { kind: 'noop' }
  | { kind: 'invalid' }
  | { kind: 'save'; body: { state: 'present' | 'not_recorded'; value: Record<string, { low: number | null; high: number | null }> | null; expected_version: number | null } };

export function planSave(draft: RangeDraft, statement: Row | null): SavePlan {
  const value: Record<string, { low: number | null; high: number | null }> = {};
  for (const v of RANGE_VITALS) {
    const low = parseLimit(draft[v].low);
    const high = parseLimit(draft[v].high);
    if (low === 'bad' || high === 'bad' || (low !== null && high !== null && low >= high)) return { kind: 'invalid' };
    if (low !== null || high !== null) value[v] = { low, high };
  }
  const any = Object.keys(value).length > 0;
  // An unchanged draft must not write a new identical version.
  const saved = prefill(statement);
  if (RANGE_VITALS.every((v) => draft[v].low.trim() === saved[v].low && draft[v].high.trim() === saved[v].high)) return { kind: 'noop' };
  // Nothing to clear unless the current statement holds ranges.
  if (!any && statement?.field_state !== 'present') return { kind: 'noop' };
  return { kind: 'save', body: { state: any ? 'present' : 'not_recorded', value: any ? value : null, expected_version: statement?.version ?? null } };
}
