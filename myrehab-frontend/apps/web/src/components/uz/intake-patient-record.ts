/**
 * The patient record the intake screen reuses instead of asking for it again.
 *
 * `GET /doctor-patient/patient/{id}/chart` already returns the medications, the
 * recent symptom logs, the unresolved alerts, the MDT coordinator and the last
 * twenty recorded task executions — the same aggregate the patient chart screen
 * renders (components/patient-chart-gate.tsx:296). The intake screen asked for
 * none of it and offered a doctor an empty textarea instead, so the
 * medication list a nurse had already entered had to be retyped from memory
 * into the text a rehabilitation plan is generated from.
 *
 * Two separate jobs live here and are deliberately kept apart:
 *
 *   `summariseRecord` answers "what does the record say", for the strip the
 *   doctor reads. It counts and it never interprets.
 *
 *   `composeRecordBlock` answers "what would that look like as case history",
 *   for the one action that inserts it into the textarea. The text it produces
 *   is labelled, dated where the record carries a date, and lands in the field
 *   the doctor edits before generating — an extract the clinician has not read
 *   must never become the silent basis of a clinical plan, which is the same
 *   rule composer-attachments.tsx applies to an uploaded document.
 *
 * ACUTE is defined here, once, from values the backend actually emits:
 * `Notification.priority` is `critical | high | medium | normal | low`
 * (backend app/services/alert_compat.py:10) and `DailyTask.red_flag_triggered`
 * is a boolean the patient's own execution record sets. Anything else is not
 * an acute signal and is not treated as one.
 */
import { apiFetch } from "@/lib/api";

export type ChartMedication = {
  drug_name?: string | null;
  dose?: string | null;
  frequency?: string | null;
  indication?: string | null;
  is_active?: boolean | null;
};

export type ChartSymptom = {
  log_date?: string | null;
  pain_score?: number | null;
  pain_location?: string | null;
  fatigue_level?: string | null;
  has_swelling?: boolean | null;
  flare_type?: string | null;
  notes?: string | null;
};

export type ChartAlert = {
  id?: number;
  title?: string | null;
  body?: string | null;
  priority?: string | null;
  notification_type?: string | null;
  created_at?: string | null;
};

/** One dated fact the chart states about the patient (backend ChartContextEntry). */
export type ChartContextEntry = {
  field: string;
  value: unknown;
  source?: string | null;
  observed_at?: string | null;
};

export type ChartTaskExecution = {
  exercise_name?: string | null;
  scheduled_date?: string | null;
  red_flag_triggered?: boolean | null;
  pain_level_before?: number | null;
  pain_level_after?: number | null;
};

export type PatientRecord = {
  medications: ChartMedication[];
  activeMedicationCount: number;
  symptoms: ChartSymptom[];
  lastSymptom: ChartSymptom | null;
  alerts: ChartAlert[];
  mdtOwner: { name?: string | null; role?: string | null; team_name?: string | null } | null;
  executions: ChartTaskExecution[];
  /** Diagnosis, comorbidities, contraindications, allergies… as the chart states them. */
  clinicalContext: ChartContextEntry[];
  /** Function, mobility, goals, baseline measures as the chart states them. */
  rehabilitationContext: ChartContextEntry[];
};

/** Loaded, still loading, or failed — with the failure kept, never swallowed. */
export type RecordState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "forbidden" }
  | { status: "error" }
  | { status: "ready"; record: PatientRecord };

const array = <T,>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

const ACUTE_PRIORITIES = new Set(["critical", "high"]);
/* Notification types that are the WORKFLOW talking about the patient, not the
   patient's condition: a plan awaiting review, a delivered plan, an MDT
   session, a reminder, a digest. The chart lists every unresolved notification
   for the patient (patient_chart_service._build_alerts), and six
   `plan_requires_review` rows at priority critical made the Input screen
   announce an acute alert for a patient with none (staging patient 2,
   2026-09-06). An acute signal is a clinical alert at high priority; anything
   the workflow emitted about plans, teams or schedules is never one. */
const WORKFLOW_NOTIFICATION_PREFIXES = ["plan_", "mdt_", "task_", "digest_", "tier", "bundle", "reminder", "message", "news", "system", "billing", "financial"];

export function isWorkflowNotification(type: string | null | undefined): boolean {
  const value = String(type ?? "").toLowerCase();
  return WORKFLOW_NOTIFICATION_PREFIXES.some((prefix) => value.startsWith(prefix));
}

function isAcuteAlert(alert: ChartAlert): boolean {
  return (
    ACUTE_PRIORITIES.has(String(alert.priority ?? "").toLowerCase()) &&
    !isWorkflowNotification(alert.notification_type)
  );
}

export type RecordSummary = {
  activeMedications: number;
  alerts: number;
  acuteAlerts: number;
  redFlags: number;
  lastSymptom: ChartSymptom | null;
  /** True when the record carries something a plan must be written around. */
  acute: boolean;
  /** True when nothing in the record can be reused, so the strip says so. */
  empty: boolean;
};

export function summariseRecord(record: PatientRecord): RecordSummary {
  const clinicalAlerts = record.alerts.filter((alert) => !isWorkflowNotification(alert.notification_type));
  const acuteAlerts = clinicalAlerts.filter(isAcuteAlert).length;
  const redFlags = record.executions.filter((item) => item.red_flag_triggered === true).length;
  const activeMedications = record.activeMedicationCount;
  const context = (record.clinicalContext?.length ?? 0) + (record.rehabilitationContext?.length ?? 0);
  return {
    activeMedications,
    alerts: clinicalAlerts.length,
    acuteAlerts,
    redFlags,
    lastSymptom: record.lastSymptom,
    acute: acuteAlerts > 0 || redFlags > 0,
    empty:
      activeMedications === 0 &&
      clinicalAlerts.length === 0 &&
      redFlags === 0 &&
      context === 0 &&
      record.lastSymptom === null,
  };
}

export async function fetchPatientRecord(
  patientId: number,
  lang: string,
  signal: AbortSignal,
): Promise<RecordState> {
  const response = await apiFetch(
    `/doctor-patient/patient/${encodeURIComponent(String(patientId))}/chart?lang=${encodeURIComponent(lang)}`,
    { signal },
  );
  // 403 and 404 are the same answer from the doctor's side: this patient's
  // record is not readable by them. Separated from a transport failure because
  // only one of the two is worth retrying.
  if (response.status === 403 || response.status === 404) return { status: "forbidden" };
  if (!response.ok) return { status: "error" };
  const body = (await response.json()) as Record<string, unknown>;
  const symptoms = array<ChartSymptom>(body.recent_symptoms);
  const medications = array<ChartMedication>(body.medications);
  const lastSymptom =
    (body.last_symptom as ChartSymptom | null | undefined) ?? symptoms[0] ?? null;
  return {
    status: "ready",
    record: {
      medications,
      activeMedicationCount:
        typeof body.active_medication_count === "number"
          ? body.active_medication_count
          : medications.filter((item) => item.is_active !== false).length,
      symptoms,
      lastSymptom,
      alerts: array<ChartAlert>(body.alerts),
      mdtOwner:
        body.mdt_owner && typeof body.mdt_owner === "object"
          ? (body.mdt_owner as PatientRecord["mdtOwner"])
          : null,
      executions: array<ChartTaskExecution>(body.recent_task_executions),
      clinicalContext: array<ChartContextEntry>(body.clinical_context).filter(isContextEntry),
      rehabilitationContext: array<ChartContextEntry>(body.rehabilitation_context).filter(isContextEntry),
    },
  };
}

function isContextEntry(item: ChartContextEntry): boolean {
  return Boolean(item && typeof item.field === "string" && item.field && item.value !== null && item.value !== undefined && item.value !== "");
}

/** A context value as one readable line: scalars as text, lists and objects as their values joined. */
export function contextValueText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(contextValueText).filter(Boolean).join("; ");
  if (typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      /* The record's own values; a nested field's code is not a label. */
      .map(([, item]) => contextValueText(item))
      .filter(Boolean)
      .join(", ");
  }
  return String(value).trim();
}


/** Labels the composed block uses, supplied by the caller so they are translated. */
export type RecordBlockLabels = {
  title: string;
  medications: string;
  symptoms: string;
  alerts: string;
  flags: string;
  pain: string;
  clinicalContext?: string;
  rehabilitationContext?: string;
  /** A chart field's name in the doctor's language (the intakeCtx_* key, else planFieldOther). */
  field?: (field: string) => string;
};

function medicationLine(item: ChartMedication): string {
  const parts = [item.drug_name, item.dose, item.frequency, item.indication]
    .map((value) => String(value ?? "").trim())
    .filter(Boolean);
  return parts.join(" · ");
}

function symptomLine(item: ChartSymptom, painLabel: string): string {
  const parts: string[] = [];
  const date = String(item.log_date ?? "").slice(0, 10);
  if (date) parts.push(date);
  if (typeof item.pain_score === "number") parts.push(`${painLabel} ${item.pain_score}/10`);
  const location = String(item.pain_location ?? "").trim();
  if (location) parts.push(location);
  const flare = String(item.flare_type ?? "").trim();
  if (flare) parts.push(flare);
  const notes = String(item.notes ?? "").trim();
  if (notes) parts.push(notes);
  return parts.join(" · ");
}

/**
 * The record as case-history text.
 *
 * Empty sections are omitted rather than printed as headings with nothing under
 * them: a heading with no content reads to the generator as an assertion that
 * the patient has no medications, which is a different claim from the record
 * not holding any.
 */
export function composeRecordBlock(record: PatientRecord, labels: RecordBlockLabels): string {
  const sections: string[] = [];

  /* The chart's own statements come first: they are the facts a generator
     must not be asked to rediscover from a retyped narrative. */
  const contextLines = (entries: ChartContextEntry[]) =>
    entries
      .map((entry) => {
        const text = contextValueText(entry.value);
        const date = String(entry.observed_at ?? "").slice(0, 10);
        const label = labels.field ? labels.field(entry.field) : "";
        return text ? `${label ? `${label}: ` : ""}${text}${date ? ` (${date})` : ""}` : "";
      })
      .filter(Boolean);
  const clinical = contextLines(record.clinicalContext ?? []);
  if (clinical.length && labels.clinicalContext)
    sections.push(`${labels.clinicalContext}:\n${clinical.map((line) => `- ${line}`).join("\n")}`);
  const rehabilitation = contextLines(record.rehabilitationContext ?? []);
  if (rehabilitation.length && labels.rehabilitationContext)
    sections.push(`${labels.rehabilitationContext}:\n${rehabilitation.map((line) => `- ${line}`).join("\n")}`);

  const medications = record.medications
    .filter((item) => item.is_active !== false)
    .map(medicationLine)
    .filter(Boolean);
  if (medications.length)
    sections.push(`${labels.medications}:\n${medications.map((line) => `- ${line}`).join("\n")}`);

  const symptoms = record.symptoms
    .map((item) => symptomLine(item, labels.pain))
    .filter(Boolean)
    .slice(0, 5);
  if (symptoms.length)
    sections.push(`${labels.symptoms}:\n${symptoms.map((line) => `- ${line}`).join("\n")}`);

  const alerts = record.alerts
    .map((item) =>
      [String(item.title ?? "").trim(), String(item.body ?? "").trim()].filter(Boolean).join(" — "),
    )
    .filter(Boolean);
  if (alerts.length)
    sections.push(`${labels.alerts}:\n${alerts.map((line) => `- ${line}`).join("\n")}`);

  const flagged = record.executions
    .filter((item) => item.red_flag_triggered === true)
    .map((item) => {
      const date = String(item.scheduled_date ?? "").slice(0, 10);
      const name = String(item.exercise_name ?? "").trim();
      const before = item.pain_level_before;
      const after = item.pain_level_after;
      const pain =
        typeof before === "number" && typeof after === "number"
          ? `${labels.pain} ${before} → ${after}`
          : "";
      return [date, name, pain].filter(Boolean).join(" · ");
    })
    .filter(Boolean);
  if (flagged.length)
    sections.push(`${labels.flags}:\n${flagged.map((line) => `- ${line}`).join("\n")}`);

  if (!sections.length) return "";
  return `${labels.title}\n${sections.join("\n\n")}`;
}
