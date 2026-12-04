/**
 * Patient 360 data: the wire shapes and the readers, in one place.
 *
 * Every figure on the chart comes from one of these reads; nothing is computed
 * from clinical values except counting rows and picking the newest reading.
 *
 *   GET  /doctor-patient/patient/{id}/chart       identity, care team, record, lists
 *   GET  /plans/patient/{id}                       approved plans
 *   GET  /plans/jobs?patient_id={id}               generations (this doctor's)
 *   GET  /patient-vitals/{id}                      vital sign readings
 *   GET  /plans/patient360/{id}/timeline           integrated timeline (cursor)
 *   GET  /plans/patient360/{id}/series             recorded measurements for charts
 *   PUT  /plans/patient360/{id}/record/{field}     a clinician's statement (versioned)
 *   GET  /plans/patient360/{id}/record/{field}/history
 */
import { apiFetch } from '@/lib/api';
import { readContextEntry, type ContextEntry } from './field-state';

export const P360_API = '/plans/patient360';

export type Identity = {
  patient_id: number;
  name?: string | null;
  date_of_birth?: string | null;
  age_years?: number | null;
  gender_as_recorded?: string | null;
  primary_language?: string | null;
  enrollment_status?: string | null;
  enrolled_at?: string | null;
  external_patient_code?: string | null;
};

export type CareMember = {
  role: string;
  name?: string | null;
  user_id?: number | null;
  since?: string | null;
  source: string;
  detail?: string | null;
};

export type ChartMedication = { drug_name?: string | null; drug_name_state?: string; dose?: string | null; frequency?: string | null; drug_class?: string | null; indication?: string | null; is_active?: boolean };
export type ChartSymptom = { log_date: unknown; pain_score?: number | null; pain_location?: string | null; fatigue_level?: string | null; has_swelling?: boolean | null; flare_type?: string | null; notes?: string | null };
export type ChartAlert = { id: number; title: string; body?: string | null; priority: string; notification_type?: string | null; created_at?: string | null };
export type TaskExecution = {
  task_id: number;
  exercise_name: string;
  scheduled_date: string;
  status: string;
  prescribed_sets?: number | null;
  prescribed_reps?: number | null;
  prescribed_duration_minutes?: number | null;
  completed_sets?: number | null;
  completed_reps?: number | null;
  completed_duration_minutes?: number | null;
  pain_level_before?: number | null;
  pain_level_after?: number | null;
  difficulty_rating?: number | null;
  completed_at?: string | null;
  recording_source: 'patient' | 'offline_patient' | 'caregiver';
  assistance_level?: string | null;
  red_flag_triggered: boolean;
  clinician_reviewed_at?: string | null;
  clinician_review_disposition?: string | null;
  patient_notes?: string | null;
};

export type PatientChart = {
  patient_id: number;
  identity: Identity | null;
  care_team: CareMember[];
  medications: ChartMedication[];
  active_medication_count: number;
  recent_symptoms: ChartSymptom[];
  alerts: ChartAlert[];
  recent_task_executions: TaskExecution[];
  record: ContextEntry[];
};

export type PatientPlanItem = { plan_id: number; version_number?: number | null; diagnosis?: string | null; status?: string | null; created_at?: string | null };
export type JobListItem = { job_id: string; status: string; outcome?: string | null; plan_id?: number | null; created_at?: string | null };
export type VitalReading = {
  id: number;
  recorded_by?: number | null;
  recorded_at?: string | null;
  systolic_bp?: number | null;
  diastolic_bp?: number | null;
  heart_rate?: number | null;
  respiratory_rate?: number | null;
  temperature?: number | null;
  spo2?: number | null;
  blood_glucose?: number | null;
  weight_kg?: number | null;
  notes?: string | null;
};

export type TimelineEvent = { at: string; kind: string; ref: Record<string, unknown> } & Record<string, unknown>;
export type TimelinePage = { events: TimelineEvent[]; next_before: string | null };

export type SeriesPoint = { at: string; value: number | null };
export type Series = {
  since: string;
  vitals: Array<{ parameter: string; unit: string; points: SeriesPoint[] }>;
  adherence: Array<{ day: string; prescribed: number; completed: number; flagged: number }>;
  outcomes: Array<{ tool: string; body_region?: string | null; side?: string | null; unit?: string | null; max?: number | null; points: SeriesPoint[] }>;
  pain: { unit: string; points: SeriesPoint[] };
};

export type RecordVersion = {
  entry_id: number;
  field: string;
  state: string;
  value?: unknown;
  reason?: string | null;
  source: string;
  version: number;
  is_current: boolean;
  recorded_at?: string | null;
  recorded_by_name?: string | null;
};

const arr = <T,>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

/** The chart body, read into the shape the screen uses. Missing lists stay empty, never invented. */
export function readChart(body: Record<string, unknown>, fallbackId: number): PatientChart {
  const record = [...arr<unknown>(body.clinical_context), ...arr<unknown>(body.rehabilitation_context)]
    .map(readContextEntry)
    .filter((entry): entry is ContextEntry => entry !== null);
  const medications = arr<ChartMedication>(body.medications);
  return {
    patient_id: typeof body.patient_id === 'number' ? body.patient_id : fallbackId,
    identity: body.identity && typeof body.identity === 'object' ? (body.identity as Identity) : null,
    care_team: arr<CareMember>(body.care_team),
    medications,
    active_medication_count: typeof body.active_medication_count === 'number' ? body.active_medication_count : medications.filter((m) => m.is_active !== false).length,
    recent_symptoms: arr<ChartSymptom>(body.recent_symptoms),
    alerts: arr<ChartAlert>(body.alerts),
    recent_task_executions: arr<TaskExecution>(body.recent_task_executions),
    record,
  };
}

export async function fetchTimeline(patientId: number, before: string | null, signal?: AbortSignal): Promise<TimelinePage> {
  const query = new URLSearchParams({ limit: '50' });
  if (before) query.set('before', before);
  const response = await apiFetch(`${P360_API}/${patientId}/timeline?${query}`, { signal });
  if (!response.ok) throw new Error(`timeline ${response.status}`);
  const body = (await response.json()) as Partial<TimelinePage>;
  return { events: arr<TimelineEvent>(body.events), next_before: typeof body.next_before === 'string' ? body.next_before : null };
}

export async function fetchSeries(patientId: number, signal?: AbortSignal): Promise<Series> {
  const response = await apiFetch(`${P360_API}/${patientId}/series?days=90`, { signal });
  if (!response.ok) throw new Error(`series ${response.status}`);
  const body = (await response.json()) as Partial<Series>;
  return {
    since: String(body.since ?? ''),
    vitals: arr(body.vitals),
    adherence: arr(body.adherence),
    outcomes: arr(body.outcomes),
    pain: body.pain && typeof body.pain === 'object' ? { unit: String(body.pain.unit ?? ''), points: arr(body.pain.points) } : { unit: '', points: [] },
  };
}

export async function fetchHistory(patientId: number, field: string): Promise<RecordVersion[]> {
  const response = await apiFetch(`${P360_API}/${patientId}/record/${encodeURIComponent(field)}/history`);
  if (!response.ok) throw new Error(`history ${response.status}`);
  return arr<RecordVersion>(await response.json());
}

export type SaveOutcome = { ok: true; entry: RecordVersion } | { ok: false; reason: 'conflict' | 'refused' | 'failed'; code?: string };

export async function saveStatement(
  patientId: number,
  field: string,
  body: { state: string; value: unknown; reason: string | null; source: string; expected_version: number | null },
): Promise<SaveOutcome> {
  try {
    const response = await apiFetch(`${P360_API}/${patientId}/record/${encodeURIComponent(field)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (response.ok) return { ok: true, entry: (await response.json()) as RecordVersion };
    if (response.status === 409) return { ok: false, reason: 'conflict' };
    if (response.status === 422) {
      const detail = ((await response.json().catch(() => ({}))) as { detail?: { code?: string } }).detail;
      return { ok: false, reason: 'refused', code: detail?.code };
    }
    return { ok: false, reason: 'failed' };
  } catch {
    return { ok: false, reason: 'failed' };
  }
}

export type PlanViewExercise = {
  plan_exercise_id: number;
  exercise_id?: string | null;
  name: string;
  name_source: 'registry' | 'plan';
  instruction?: string | null;
  instruction_source: 'registry' | 'plan' | 'none';
  sets?: number | null;
  reps?: number | null;
  hold_seconds?: number | null;
  duration_minutes?: number | null;
  frequency?: string | null;
  days_per_week?: number | null;
  precautions?: string | null;
  contraindications?: string | null;
  stop_if_pain_exceeds?: number | null;
  video_url?: string | null;
  video_source?: string | null;
  thumbnail_url?: string | null;
  media_state: 'available' | 'doctor_added' | 'library_unbound' | 'missing';
};
export type PlanViewPhase = {
  phase_number: number;
  name?: string | null;
  clinical_goals?: string | null;
  expected_duration_days?: number | null;
  is_current: boolean;
  started_at?: string | null;
  completed_at?: string | null;
  max_pain_threshold?: number | null;
  exercises: PlanViewExercise[];
};
export type PlanView = {
  plan: null | {
    plan_id: number;
    version_number?: number | null;
    status?: string | null;
    diagnosis?: string | null;
    diagnosis_stage?: string | null;
    approved_at?: string | null;
    current_phase_number?: number | null;
    total_phases?: number | null;
    duration_weeks?: number | null;
    short_term_goals?: string | null;
    long_term_goals?: string | null;
    phases: PlanViewPhase[];
  };
};

export async function fetchPlanView(patientId: number, lang: string, signal?: AbortSignal): Promise<PlanView> {
  const response = await apiFetch(`${P360_API}/${patientId}/plan?lang=${encodeURIComponent(lang)}`, { signal });
  if (!response.ok) throw new Error(`plan ${response.status}`);
  const body = (await response.json()) as PlanView;
  return { plan: body && body.plan ? { ...body.plan, phases: arr<PlanViewPhase>(body.plan.phases).map((p) => ({ ...p, exercises: arr<PlanViewExercise>(p.exercises) })) } : null };
}
