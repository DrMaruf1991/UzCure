/**
 * ONE SEVERITY ON EVERY ALERT THE DOCTOR READS (owner rule, 2026-10-05: every
 * safety alert and every acute or emergency finding, an uncertain acute one and
 * a drug interaction included, renders RED).
 *
 * The review screen inferred loudness from one field per record: an acute
 * review was red only in the ACUTE_ACTIVATION_REVIEW state, so an UNCERTAIN
 * acute concern (state DOCTOR_ATTENTION) was amber (plan-safety-review.tsx), a
 * safety alert row wore the amber rule, and a "Caution" interaction was amber.
 *
 * The engine now states it on each doctor-facing record as `alert_severity`
 * (backend application/alert_severity.py): "critical" renders red, "attention"
 * amber, "none" is not an alert. The screen reads that field first. A record
 * from a server that does not yet send it (the deployed staging API) is placed
 * by its own server-owned type and state, failing closed: an alert of unknown
 * loudness is red, never quiet. No clinical text is read; no keyword, no
 * threshold.
 */
export type AlertSeverity = "critical" | "attention" | "none";
export type AlertTone = "danger" | "warning" | "neutral";

type Row = Readonly<Record<string, unknown>>;

const word = (value: unknown): string => (typeof value === "string" ? value.trim() : "");

/** The severity the server declared on the record, or null when it declared none. */
export function declaredSeverity(row: unknown): AlertSeverity | null {
  if (!row || typeof row !== "object") return null;
  const value = word((row as Row).alert_severity).toLowerCase();
  return value === "critical" || value === "attention" || value === "none" ? value : null;
}

/** A patient-specific safety alert is an alert: red unless the server says otherwise. */
export function safetyAlertSeverity(row: unknown): AlertSeverity {
  return declaredSeverity(row) ?? "critical";
}

/** A drug interaction: the entity's own `severity` ("Block" | "Caution" | "OK").
    Anything but an explicit "OK" is an alert, and an alert is red. */
export function interactionSeverity(row: unknown): AlertSeverity {
  const declared = declaredSeverity(row);
  if (declared) return declared;
  const severity = row && typeof row === "object" ? word((row as Row).severity).toLowerCase() : "";
  return severity === "ok" ? "none" : "critical";
}

/** The signed safety review (`__meta.artifact.safety_review`): an acute review,
    any acute concern the first call did not dismiss (certain or not), and a
    current-acute judgement of UNCERTAIN or CURRENT_UNRESOLVED are critical. */
export function safetyReviewSeverity(record: unknown): AlertSeverity {
  const declared = declaredSeverity(record);
  if (declared) return declared;
  if (!record || typeof record !== "object") return "none";
  const review = record as Row;
  const state = word(review.state).toUpperCase();
  if (state === "ACUTE_ACTIVATION_REVIEW") return "critical";
  const concerns = Array.isArray(review.concerns) ? review.concerns.filter((row) => row && typeof row === "object") : [];
  const status = word(review.current_acute_status).toUpperCase();
  if (concerns.length || status === "UNCERTAIN" || status === "CURRENT_UNRESOLVED") return "critical";
  return state === "DOCTOR_ATTENTION" ? "attention" : "none";
}

export function alertTone(severity: AlertSeverity): AlertTone {
  return severity === "critical" ? "danger" : severity === "attention" ? "warning" : "neutral";
}
