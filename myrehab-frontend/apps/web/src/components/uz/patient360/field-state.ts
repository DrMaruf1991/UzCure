/**
 * The condition a Patient 360 field is in, as the server states it.
 *
 * The rule this file exists to enforce is that the client never infers a
 * clinical condition from the shape of a value. `null` does not mean "none",
 * `0` does not mean "no pain", an empty array does not mean "no allergies", and
 * a missing key does not mean "not applicable". Only the server can tell those
 * apart, and since 2026-10-18 it does for EVERY field of the chart vocabulary
 * (engine `app/schemas/chart_vocabulary.py`, `patient_chart_service._build_context`):
 * `present`, `not_recorded`, or the clinician's own statement with its reason,
 * author and version.
 *
 * The client used to pad the fields the server left out with identical
 * "Unknown" rows — 37 of them, 47 % of the page on staging (Astra P360-01). That
 * padding was the visible half of a server that stated nothing; it is gone with
 * the cause. An unrecognised state still maps to `withheld`-like caution: it is
 * shown as "Unknown", never promoted to a fact.
 */

/** Mirrors `CHART_FIELD_STATES` in the engine's app/schemas/chart_vocabulary.py. */
export const FIELD_STATES = [
  'present',
  'not_recorded',
  'not_assessed',
  'pending_verification',
  'not_applicable',
  'unavailable',
  'withheld',
  'stale',
] as const;

export type FieldState = (typeof FIELD_STATES)[number] | 'unknown';

/** What a clinician may state through PUT /plans/patient360/{id}/record/{field}. */
export const DOCTOR_STATED_STATES = [
  'present',
  'pending_verification',
  'not_recorded',
  'not_assessed',
  'not_applicable',
  'unavailable',
] as const;
export type DoctorStatedState = (typeof DOCTOR_STATED_STATES)[number];

/** States that carry a value. */
export const VALUE_STATES: ReadonlySet<string> = new Set(['present', 'pending_verification', 'stale']);
/** States whose statement must say why. */
export const REASON_REQUIRED_STATES: ReadonlySet<string> = new Set(['not_applicable']);

const KNOWN: ReadonlySet<string> = new Set(FIELD_STATES);

/** An unrecognised state is deliberately NOT treated as `present`. */
export function readFieldState(raw: unknown): FieldState {
  return typeof raw === 'string' && KNOWN.has(raw) ? (raw as FieldState) : 'unknown';
}

/** Does this state permit rendering the accompanying value? (pending is shown, marked pending) */
export function statePresentsValue(state: FieldState): boolean {
  return VALUE_STATES.has(state);
}

/** One context entry as the chart endpoint sends it. */
export type ContextEntry = {
  field: string;
  value: unknown;
  field_state: FieldState;
  source?: string | null;
  observed_at?: string | null;
  domain?: string | null;
  reason?: string | null;
  recorded_by_name?: string | null;
  version?: number | null;
  entry_id?: number | null;
};

/**
 * Normalise one wire entry. A row whose state says a value is present but which
 * carries no value is contradictory; it is downgraded rather than trusted.
 */
export function readContextEntry(raw: unknown): ContextEntry | null {
  if (!raw || typeof raw !== 'object') return null;
  const row = raw as Record<string, unknown>;
  const field = typeof row.field === 'string' ? row.field : '';
  if (!field) return null;
  let state = readFieldState(row.field_state);
  if (statePresentsValue(state) && (row.value === null || row.value === undefined)) state = 'unknown';
  const text = (key: string) => (typeof row[key] === 'string' ? (row[key] as string) : null);
  return {
    field,
    value: row.value ?? null,
    field_state: state,
    source: text('source'),
    observed_at: text('observed_at'),
    domain: text('domain'),
    reason: text('reason'),
    recorded_by_name: text('recorded_by_name'),
    version: typeof row.version === 'number' ? row.version : null,
    entry_id: typeof row.entry_id === 'number' ? row.entry_id : null,
  };
}

/** Sources that are a clinician's statement (or none); every other source is the field's own table. */
const STATEMENT_SOURCES: ReadonlySet<string> = new Set(['clinician', 'patient_reported', 'none']);

/** The row is a value its own table records (baseline, allergy, laboratory result, patient record). */
export function isRecordedValue(entry: ContextEntry): boolean {
  return Boolean(entry.source) && !STATEMENT_SOURCES.has(entry.source as string) && entry.field_state === 'present';
}

/** i18n key for a state's short label, e.g. `p360State_not_recorded`. */
export const STATE_KEY_PREFIX = 'p360State_';
/** i18n key for a field code's clinical name, e.g. `p360Field_comorbidities`. */
export const FIELD_KEY_PREFIX = 'p360Field_';
