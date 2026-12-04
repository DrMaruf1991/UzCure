/**
 * ONE PATIENT'S PREVIOUS PLANS, ASKED OF THE SERVER FOR THAT PATIENT (FE-3).
 *
 * The composer read the doctor's latest 100 jobs across every patient
 * (GET /plans/jobs?limit=100) and kept the selected patient's rows on the
 * client. A patient whose plans were all older than the doctor's 100 most
 * recent jobs read "No plans yet for this patient." — a definite clinical
 * negative about a record nobody had read — and the same heavy list was asked
 * again on every patient switch. The list route filters by patient itself
 * (routes.py list_plan_jobs `patient_id`), so the patient's own newest rows
 * and their true total are asked for, once per patient per screen.
 */
export const PATIENT_HISTORY_LIMIT = 6;

export function patientHistoryPath(patientId: number): string {
  return `/plans/jobs?patient_id=${encodeURIComponent(String(patientId))}&limit=${PATIENT_HISTORY_LIMIT}`;
}

export type PatientHistory<T> = { items: T[]; total: number };

/** The answer for one patient: only that patient's rows (a body naming
    another patient is not painted), and the server's total when it says one. */
export function readPatientHistory<T extends { patient_id?: number | null }>(payload: unknown, patientId: number): PatientHistory<T> {
  const body = payload && typeof payload === "object" ? (payload as { items?: unknown; total?: unknown }) : {};
  const items = (Array.isArray(body.items) ? (body.items as T[]) : []).filter((item) => item && item.patient_id === patientId);
  const total = typeof body.total === "number" && Number.isFinite(body.total) && body.total >= items.length ? body.total : items.length;
  return { items: items.slice(0, PATIENT_HISTORY_LIMIT), total };
}
