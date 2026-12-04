/**
 * One shared way to turn a server enum value into the reader's-language label.
 *
 * THE DEFECT THIS CLOSES (trace SR-I18N-FE, i18n:raw-server-enum). Every page
 * that showed a backend enum value — the care-team role on Patients
 * ("primary"), the plan-generation audit action and status on Audit, the
 * inbox alert severity/source/category — had grown its OWN small lookup
 * table and its OWN "unknown value" fallback, duplicated per file
 * (doctor-inbox-gate.tsx, doctor-audit-gate.tsx each carried a copy). A value
 * added to one page's table was never added to the others', so the same
 * concept read differently depending on which screen showed it, and a raw
 * value slipping through on a page nobody had audited yet stayed raw
 * indefinitely because there was nothing to run against it.
 *
 * This module is that "something to run against it": one generic resolver
 * (`vocabularyLabel`) plus the vocabularies themselves, registered once, so
 * every caller sees the same value and an un-covered value fails the same way
 * everywhere — a labelled, translated "Unspecified", never the raw token.
 *
 * `scripts/check-i18n-glossary.mjs` and the `i18n-enum-primitive` Playwright
 * spec both read the *rendered* output for the pages listed in this unit's
 * mandate; this file is what makes their output consistent in the first
 * place.
 */
import { codeText, type Translate } from "./index";

/** A closed backend vocabulary: lowercase server value -> [corpus key, English fallback]. */
export type Vocabulary = Readonly<Record<string, readonly [key: string, fallback: string]>>;

/**
 * Resolve one value through a vocabulary, or fall back to a translated
 * "unspecified" rather than the raw backend token.
 *
 * Case-insensitive because the four call sites this replaces disagreed on
 * whether the backend sends "primary" or the frontend had already
 * `.toLowerCase()`d it — normalising here means neither caller has to know.
 */
export function vocabularyLabel(
  value: string | null | undefined,
  vocabulary: Vocabulary,
  unknown: readonly [key: string, fallback: string],
  t: Translate,
): string {
  const entry = vocabulary[String(value ?? "").trim().toLowerCase()];
  if (entry) return t(entry[0], entry[1]);
  return t(unknown[0], unknown[1]);
}

/* --------------------------------------------------------- assignment role -- */

/**
 * `PatientSummary.assignment_role` / `Patient360.assignment_role`
 * ("primary" | "secondary" | "consulting").
 *
 * The corpus already carries `p360Role_*` — Patient 360 has translated this
 * correctly since before this unit — so the fix for Patients (which rendered
 * the raw token, i18n:patients-roster) is to resolve through the SAME keys,
 * not to invent a second table that could drift from the first.
 */
/* EVERY ROLE THE SERVER ASSIGNS, resolved through the corpus. The list held
   primary/secondary/consulting while `doctor_patient.role` defaults to
   "specialist" (backend models/doctor_patient.py), so the badge printed the raw
   English token in ru and uz-Cyrl on every chart (Astra P360-06, 2026-10-18).
   Care-team roles from the chart (gp, patronage_nurse, caregiver, mdt_lead,
   mdt_member) resolve the same way. A role the corpus does not carry yet is
   named by the localized "unrecognised value (code)" line, never as English. */
const ASSIGNMENT_ROLE_KEYS = ["primary", "secondary", "consulting", "specialist", "gp", "patronage_nurse", "caregiver", "mdt_lead", "mdt_member"] as const;

export function roleLabel(value: string | null | undefined, t: Translate): string {
  const v = String(value ?? "").trim().toLowerCase();
  if (!v) return t("p360RoleUnknown", "Unspecified role");
  if ((ASSIGNMENT_ROLE_KEYS as readonly string[]).includes(v)) {
    const known = t(`p360Role_${v}`, "");
    if (known) return known;
  }
  return codeText(t, "p360Role_", v);
}

/* -------------------------------------------------------------- severity -- */

/**
 * Backend alert/notification severity, resolved through the audited corpus.
 *
 * Moved here from doctor-inbox-gate.tsx, where it was the only copy — Patient
 * 360 renders the same domain concept (`alert.priority`) through its own
 * `p360Priority_*` keys. The two corpora are NOT merged into one vocabulary:
 * "Critical" agrees with the Russian feminine noun for severity
 * (Критическая) on Inbox and the masculine noun for priority (Критический)
 * on Patient 360 — same root word, correct grammatical agreement for two
 * different host nouns in the sentence, not a glossary divergence. See
 * glossary.json for the term this unit DID find genuinely divergent.
 */
export const SEVERITY_VOCAB: Vocabulary = Object.freeze({
  critical: ["cgSeverityCritical", "Critical"],
  high: ["cgSeverityHigh", "High"],
  medium: ["cgSeverityMedium", "Medium"],
  normal: ["inboxSeverityNormal", "Routine"],
  low: ["cgSeverityLow", "Low"],
});
export const SEVERITY_UNKNOWN = ["inboxSeverityUnknown", "Unspecified severity"] as const;

export function severityLabel(value: string | null | undefined, t: Translate): string {
  return vocabularyLabel(value, SEVERITY_VOCAB, SEVERITY_UNKNOWN, t);
}

/* ------------------------------------------------------- inbox handling -- */

/**
 * How far an inbox item has been handled — the ONE word on an inbox card that
 * answers "what has been done with this?".
 *
 * THE DEFECT THIS CLOSES (mandate §3 defect 13). The card printed
 * "Resolved" / "Read" / "Review required" from a private literal in
 * doctor-inbox-gate.tsx. Two of those words name a state the server reports
 * (`is_resolved`, `is_read`); the third names an OBLIGATION, and the
 * /api/inbox/ contract has no field that states one. So cards of the same kind
 * carried two vocabularies at once, and an unread notification was told to be
 * reviewed on the frontend's own authority.
 *
 * All three now come from one register — the handling state of the two facts
 * the server does send — through the resolver every other backend vocabulary
 * on this product already uses. The call to action stays where it is
 * actionable: the card's own "Review generated plan" link.
 */
export const INBOX_HANDLING_VOCAB: Vocabulary = Object.freeze({
  resolved: ["inboxHandlingResolved", "Resolved"],
  read: ["inboxHandlingRead", "Read"],
  unread: ["inboxHandlingUnread", "Unread"],
});
export const INBOX_HANDLING_UNKNOWN = ["inboxHandlingUnread", "Unread"] as const;

/** Resolve the two server facts to the one word the card prints. */
export function inboxHandlingLabel(
  item: { is_resolved?: boolean | null; is_read?: boolean | null },
  t: Translate,
): string {
  const state = item.is_resolved ? "resolved" : item.is_read ? "read" : "unread";
  return vocabularyLabel(state, INBOX_HANDLING_VOCAB, INBOX_HANDLING_UNKNOWN, t);
}

/* ---------------------------------------------------------- inbox source -- */

export const INBOX_SOURCE_VOCAB: Vocabulary = Object.freeze({
  alert: ["inboxSourceAlert", "Clinical alert"],
  notification: ["inboxSourceNotification", "Notification"],
});
export const INBOX_SOURCE_UNKNOWN = ["inboxSourceUnknown", "Other source"] as const;

/* -------------------------------------------------------- inbox category -- */

export const INBOX_CATEGORY_VOCAB: Vocabulary = Object.freeze({
  safety: ["inboxCategorySafety", "Safety"],
  drug_interaction: ["inboxCategoryDrugInteraction", "Drug interaction"],
  follow_up: ["inboxCategoryFollowUp", "Follow-up"],
  evidence: ["inboxCategoryEvidence", "Evidence"],
  general: ["inboxCategoryGeneral", "General"],
  clinical: ["inboxCategoryClinical", "Clinical"],
});
export const INBOX_CATEGORY_UNKNOWN = ["inboxCategoryUnknown", "Other category"] as const;

/* ---------------------------------------------------- plan-generation job -- */

/**
 * `AIAuditLog.status` — the plan-generation job lifecycle the Audit page
 * lists. Moved from doctor-audit-gate.tsx's local `statusLabel`, which was
 * the only reader of these `auditStatus*` corpus keys.
 */
export const AUDIT_STATUS_VOCAB: Vocabulary = Object.freeze({
  succeeded: ["auditStatusSucceeded", "Completed"],
  failed: ["auditStatusFailed", "Failed"],
  needs_clinician_input: ["auditStatusNeedsInput", "Needs clinician input"],
  cancelled: ["auditStatusCancelled", "Cancelled"],
  running: ["auditStatusRunning", "In progress"],
  queued: ["auditStatusQueued", "Queued"],
});
export const AUDIT_STATUS_UNKNOWN = ["auditStatusUnknown", "Unspecified"] as const;

/**
 * `AIAuditLog.action_type` — the closed set the backend actually writes
 * (verified against be/app: audit_service.py, plan_approval.py,
 * phase_progression.py, adverse_events.py, plan_save.py,
 * features/plan_generation/jobs/failure_audit.py — 2026-09-14). The Audit
 * page de-snaked every value into English for every reader; it now
 * translates the closed set and still de-snakes an unrecognised value rather
 * than hiding it, so a new backend action degrades to legible English instead
 * of a build failure.
 */
export const AUDIT_ACTION_VOCAB: Vocabulary = Object.freeze({
  plan_generation: ["auditActionPlanGeneration", "Plan generation"],
  generation_started: ["auditActionGenerationStarted", "Generation started"],
  generation_failed: ["auditPlanNotGenerated", "Plan not generated"],
  assessment_generated: ["auditActionAssessmentGenerated", "Assessment generated"],
  phase_generated: ["auditActionPhaseGenerated", "Phase generated"],
  phase_progression: ["auditActionPhaseProgression", "Phase progression"],
  feedback_triggered_regression: ["auditActionFeedbackRegression", "Feedback-triggered regression"],
  plan_approval: ["auditActionPlanApproval", "Plan approval"],
  plan_approved: ["auditActionPlanApproved", "Plan approved"],
  plan_rejection: ["auditActionPlanRejection", "Plan rejection"],
  plan_activation: ["auditActionPlanActivation", "Plan activation"],
  plan_clinical_context_edit: ["auditActionPlanContextEdit", "Clinical context edited"],
  safety_alert: ["auditActionSafetyAlert", "Safety alert"],
  adverse_event_reported: ["auditActionAdverseEvent", "Adverse event reported"],
});

/* ------------------------------------------------- registry plan status -- */

/**
 * `DoctorPatientsRegistryItemResponse.plan_status` — already normalized
 * server-side (`_normalize_registry_plan_status`, doctor/common.py) to the
 * closed set {active, completed, pending}. "pending" means the patient has no
 * CURRENTLY ACTIVE plan: either none generated yet, or the current one is
 * still in draft/validation/approval — an expired plan is normalized to
 * "completed" by the same function, not "pending" (verified against the
 * `{"completed", "expired"}` branch, 2026-09-14). "Review active plan" must
 * therefore only be offered when `plan_status === "active"`.
 */
export const REGISTRY_PLAN_STATUS_VOCAB: Vocabulary = Object.freeze({
  active: ["doctorPatientsStatusActive", "Active plan"],
  completed: ["doctorPatientsStatusCompleted", "Completed"],
  pending: ["doctorPatientsStatusPending", "No active plan"],
});
export const REGISTRY_PLAN_STATUS_UNKNOWN = ["doctorPatientsStatusPending", "No active plan"] as const;

export function registryPlanStatusLabel(value: string | null | undefined, t: Translate): string {
  return vocabularyLabel(value, REGISTRY_PLAN_STATUS_VOCAB, REGISTRY_PLAN_STATUS_UNKNOWN, t);
}

function deSnake(value: string): string {
  const words = value.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function auditActionLabel(value: string | null | undefined, t: Translate): string {
  const v = String(value ?? "").trim().toLowerCase();
  const entry = AUDIT_ACTION_VOCAB[v];
  return entry ? t(entry[0], entry[1]) : v ? deSnake(v) : t("auditActionUnknown", "Action");
}

/* ------------------------------------------------- today's schedule status --
 *
 * Teleconsult rows carry TeleconsultSession.status ("scheduled", "pending",
 * "active", "in_progress", "completed", "cancelled", "no_show") and MDT rows
 * carry MdtSession.status. Doctor Today shows both in one list, so both resolve
 * through one vocabulary — and through the SAME mdtTerm* keys the MDT screen
 * already uses, so the two screens cannot drift into two words for one state.
 * A status the services have not sent before resolves to the translated
 * "unspecified" rather than leaking a raw backend token onto a clinical screen.
 */
export const SCHEDULE_STATUS_VOCAB: Vocabulary = Object.freeze({
  scheduled: ["mdtTermScheduled", "Scheduled"],
  pending: ["mdtTermPending", "Pending"],
  active: ["mdtTermLiveNow", "Live now"],
  in_progress: ["mdtTermLiveNow", "Live now"],
  live_now: ["mdtTermLiveNow", "Live now"],
  completed: ["mdtTermCompleted", "Completed"],
  cancelled: ["mdtTermCancelled", "Cancelled"],
  no_show: ["dtScheduleNoShow", "Did not attend"],
});

export const SCHEDULE_STATUS_UNKNOWN = ["auditStatusUnknown", "Unspecified"] as const;

export function scheduleStatusLabel(value: string | null | undefined, t: Translate): string {
  return vocabularyLabel(value, SCHEDULE_STATUS_VOCAB, SCHEDULE_STATUS_UNKNOWN, t);
}
