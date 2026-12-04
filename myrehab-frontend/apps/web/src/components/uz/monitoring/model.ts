/**
 * The Monitoring page's data model: the backend shapes it reads and the pure
 * rules that turn one assigned patient into a monitoring state.
 *
 * No threshold or clinical judgment is introduced here (SR-CASE-READINESS,
 * SR-NO-DATA-STABLE): every state is a direct read of a field the doctor
 * workload, alerts or triage service already computes.
 */
import type { ReactNode } from "react";

import type { Translate } from "@/lib/i18n";
import type { MonitoringCopy } from "@/lib/monitoring-copy";

/* ─── backend shapes (GET /doctor-workload/, GET /alerts/, GET /triage/today) ─── */

export type TaskSafetyFlagSummary = {
  task_id: number;
  scheduled_date: string;
  exercise_name: string;
  reason?: string | null;
  patient_acknowledged: boolean;
};

export type PatientRiskScore = {
  patient_id: number;
  patient_name: string;
  risk_level: "critical" | "high" | "moderate" | "low" | string;
  unresolved_alerts: number;
  unreviewed_task_safety_flags?: number;
  task_safety_flags?: TaskSafetyFlagSummary[];
  avg_pain_7d?: number | null;
  adherence_rate_7d?: number | null;
  abnormal_labs: number;
  days_since_activity?: number | null;
  active_plan: boolean;
  top_concern: string;
  top_concern_code?: "none" | "unresolved_alerts" | "missing_plan" | "task_safety_flags" | string;
  top_concern_count?: number;
  /* mon:no-data-as-stable (DD-10-d/-k). See patientObserved(): absent or
     unrecognised is always treated as NOT observed, never as stable. */
  data_state?: "observed" | string | null;
};

export type WorkloadSummary = {
  total_patients: number;
  critical_count: number;
  high_count: number;
  moderate_count: number;
  low_count: number;
  patients: PatientRiskScore[];
};

export type AlertItem = {
  id: number;
  patient_id: number | null;
  type: string;
  severity: string;
  message: string;
  is_resolved: boolean;
  acknowledged_at?: string | null;
  resolved_at?: string | null;
  created_at?: string | null;
};

export type AlertListResponse = { total: number; limit: number; items: AlertItem[] };

export type AdherenceConcern = {
  patient_id: number;
  patient_name: string;
  concern?: string | null;
  issue?: string | null;
  severity?: string | null;
  adherence_percent?: number | null;
};

export type TriageAlert = {
  alert_id: number;
  patient_id: number;
  patient_name: string;
  message?: string | null;
  severity?: string | null;
  type?: string | null;
  created_at?: string | null;
};

export type TriageToday = {
  date?: string | null;
  adherence_concerns?: AdherenceConcern[] | null;
  alerts_to_review?: TriageAlert[] | null;
};

export type FetchState<T> = { status: "idle" | "loading" | "ready" | "error"; data: T | null };

export type View = "all" | "attention" | "today" | "trends" | "missing" | "resolved";

export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

/* ─── the monitoring state of one patient ─── */

/**
 * mon:no-data-as-stable (DD-10-d/-k). `risk_level: 'low'` means only "no
 * unresolved alert" — never itself proof a measurement was taken.
 *
 * `data_state` is optional: when the server SENDS it, it is authoritative.
 * When absent (the pre-`data_state` API shape), this falls back to the
 * CURRENT baseline only where the backend's EXISTING semantics already
 * guarantee a real 7-day observation happened: `avg_pain_7d` is populated
 * only when a pain reading was actually logged; `adherence_rate_7d` returns
 * exactly 0.0 whenever nothing was completed, so only a value > 0 is proof.
 */
export function patientObserved(patient: PatientRiskScore): boolean {
  const { data_state: dataState, avg_pain_7d, adherence_rate_7d } = patient;
  if (dataState !== undefined && dataState !== null) return dataState === "observed";
  return (
    (avg_pain_7d !== null && avg_pain_7d !== undefined) ||
    (adherence_rate_7d !== null && adherence_rate_7d !== undefined && adherence_rate_7d > 0)
  );
}

/** One patient's monitoring state: the server's risk level, with a 'low'
 *  patient split by whether a 7-day report actually exists. */
export type StateKey = "critical" | "high" | "moderate" | "stable" | "unconfirmed" | "other";

export const STATE_ORDER: StateKey[] = ["critical", "high", "moderate", "other", "unconfirmed", "stable"];

export function stateKeyOf(patient: PatientRiskScore): StateKey {
  if (patient.risk_level === "critical") return "critical";
  if (patient.risk_level === "high") return "high";
  if (patient.risk_level === "moderate") return "moderate";
  if (patient.risk_level === "low") return patientObserved(patient) ? "stable" : "unconfirmed";
  return "other";
}

export const STATE_TONE: Record<StateKey, Tone> = {
  critical: "danger",
  high: "warning",
  moderate: "brand",
  stable: "success",
  unconfirmed: "neutral",
  other: "neutral",
};

/** The swatch of a state in the population bar (theme tokens only). */
export const STATE_SWATCH: Record<StateKey, string> = {
  critical: "bg-risk-critical",
  high: "bg-risk-high",
  moderate: "bg-risk-moderate",
  stable: "bg-risk-low",
  unconfirmed: "bg-line-strong",
  other: "bg-soft-foreground",
};

/** The label for a patient's current state, applying the no-data-as-stable
 *  rule (never "stable" unless actually observed). */
export function stateLabel(key: StateKey, copy: MonitoringCopy, t: Translate): string {
  if (key === "unconfirmed") return t("monitoring.unconfirmedStable", "Insufficient data to confirm stability");
  const index = { critical: 0, high: 1, moderate: 2, stable: 3, other: 4 }[key];
  return copy.risk[index];
}

export function concernText(patient: PatientRiskScore, copy: MonitoringCopy): string {
  const concern = copy.concern;
  if (patient.top_concern_code === "task_safety_flags")
    return concern.task_safety_flags(patient.top_concern_count ?? patient.unreviewed_task_safety_flags ?? 0);
  if (patient.top_concern_code === "unresolved_alerts")
    return concern.unresolved_alerts(patient.top_concern_count ?? patient.unresolved_alerts);
  if (patient.top_concern_code === "missing_plan") return concern.missing_plan;
  if (patient.top_concern_code === "none") return concern.none;
  return patient.top_concern;
}

export function severityTone(severity: string | null | undefined): Tone {
  const v = String(severity ?? "").toLowerCase();
  if (v === "critical") return "danger";
  if (v === "high" || v === "medium" || v === "moderate") return "warning";
  return "neutral";
}

/** A pain reading is shown whenever the server sent one. */
export function painReading(patient: PatientRiskScore): number | null {
  return patient.avg_pain_7d === null || patient.avg_pain_7d === undefined ? null : patient.avg_pain_7d;
}

/** An adherence of exactly 0 is the server's "nothing completed", not a
 *  reading (see patientObserved), so only a value above 0 is shown. */
export function adherenceReading(patient: PatientRiskScore): number | null {
  const value = patient.adherence_rate_7d;
  return value !== null && value !== undefined && value > 0 ? value : null;
}

/* ─── the row model (DD-10): one row per patient/parameter ─── */

export type Row = {
  key: string;
  patientId: number;
  patientName: string;
  /** The patient's workload record, when the roster has one. */
  patient: PatientRiskScore | null;
  parameter: string;
  state: { label: string; tone: Tone };
  trend: ReactNode;
  context: ReactNode;
  /** Plain text of the context, for duplicate suppression. */
  contextText: string;
  updated: string;
  /** Epoch ms of the last update (sort key); null when never recorded. */
  updatedAt: number | null;
  reviewFlag?: { taskId: number; exercise: string };
};

export type Filter = "all" | StateKey | "urgent" | "flagged" | "alerts" | "labs" | "noPlan";
export type Sort = "priority" | "recent" | "name" | "pain" | "adherence";

export function matchesFilter(patient: PatientRiskScore | null, filter: Filter): boolean {
  if (filter === "all") return true;
  if (!patient) return false;
  switch (filter) {
    case "urgent":
      return patient.risk_level === "critical" || patient.risk_level === "high";
    case "flagged":
      return (patient.task_safety_flags?.length ?? 0) > 0 || (patient.unreviewed_task_safety_flags ?? 0) > 0;
    case "alerts":
      return patient.unresolved_alerts > 0;
    case "labs":
      return patient.abnormal_labs > 0;
    case "noPlan":
      return !patient.active_plan;
    default:
      return stateKeyOf(patient) === filter;
  }
}

function priorityRank(row: Row): number {
  if (!row.patient) return STATE_ORDER.length;
  return STATE_ORDER.indexOf(stateKeyOf(row.patient));
}

/** Sorts a copy; rows without the value a sort reads always go last. */
export function sortRows(rows: Row[], sort: Sort, workloadView: boolean, lang: string): Row[] {
  const out = rows.map((row, index) => ({ row, index }));
  const last = (value: number | null) => (value === null ? Number.POSITIVE_INFINITY : value);
  out.sort((a, b) => {
    let diff = 0;
    if (sort === "priority") {
      if (!workloadView) return a.index - b.index;
      diff = priorityRank(a.row) - priorityRank(b.row);
      if (!diff) diff = Number(Boolean(b.row.reviewFlag)) - Number(Boolean(a.row.reviewFlag));
      if (!diff) diff = (b.row.patient?.unresolved_alerts ?? 0) - (a.row.patient?.unresolved_alerts ?? 0);
    } else if (sort === "recent") {
      diff = last(a.row.updatedAt === null ? null : -a.row.updatedAt) - last(b.row.updatedAt === null ? null : -b.row.updatedAt);
    } else if (sort === "name") {
      diff = a.row.patientName.localeCompare(b.row.patientName, lang);
    } else if (sort === "pain") {
      const pa = a.row.patient ? painReading(a.row.patient) : null;
      const pb = b.row.patient ? painReading(b.row.patient) : null;
      diff = last(pa === null ? null : -pa) - last(pb === null ? null : -pb);
    } else if (sort === "adherence") {
      diff = last(a.row.patient ? adherenceReading(a.row.patient) : null) - last(b.row.patient ? adherenceReading(b.row.patient) : null);
    }
    if (Number.isNaN(diff)) diff = 0;
    return diff || a.index - b.index;
  });
  return out.map((entry) => entry.row);
}
