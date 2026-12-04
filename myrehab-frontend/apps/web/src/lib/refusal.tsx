/**
 * A refusal from the API, in the reader's language.
 *
 * The backend answers a refusal in three shapes. Each screen read one or two
 * of them and printed the message verbatim under a localized lead, so a
 * Russian screen showed English (review-frontend §6):
 *   {code, message}                            plan-generation DomainError
 *                                              (api/exception_handlers.py:50-56); English literals
 *   {success: false, error: {code, message}}   AppException / HTTPException (core/exception_handler.py:157-177);
 *                                              the code comes from ERROR_CODE_MAP (:46-61) when the route gave
 *                                              none, and the message is in whatever language get_message
 *                                              chose from the browser's Accept-Language (core/messages.py:1212-1233)
 *   {detail}                                   routes that build their own JSONResponse
 * The screen states the refusal from its code/reason and safe machine details.
 * Raw server prose is retained for caller compatibility but is never rendered
 * here: exceptions can echo submitted values or contain operator diagnostics.
 */
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { localizedRefusalCopy, PLAN_REFUSAL_COPY, REFUSAL_DETAIL_COPY } from "@/lib/plan-refusal-copy";
import { readRefusalDetails, refusalStatement, type RefusalDetails } from "@/lib/plan-refusal-details";

/* A patient-label line the server could not split (backend
   domain/patient_label_ambiguity.py): source id, line number, and the key that
   binds a decision to the line's exact text. Never the text itself. */
export type LabelLine = { source_id: string; line: number; key: string };
export type Refusal = { status: number; code: string; message: string; messageLang: "en" | null; reason?: string; details?: RefusalDetails; retryAfterSeconds?: number; labelLines?: LabelLine[]; /** set by the screen that sent the edit: the unconfirmed-sentences panel can offer 'Written in' */ context?: "panel" };

const BY_STATUS: Readonly<Record<number, string>> = {
  400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 409: "CONFLICT",
  413: "PAYLOAD_TOO_LARGE", 422: "VALIDATION_ERROR", 429: "RATE_LIMITED",
};

export async function readRefusal(response: Response): Promise<Refusal> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const top = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  const nested = top.error && typeof top.error === "object" ? (top.error as Record<string, unknown>) : {};
  const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
  const domain = text(top.code) !== "";
  // Pydantic exposes the admission machine code in the field-validation detail,
  // while the envelope remains VALIDATION_ERROR. Match that exact code only.
  const details = Array.isArray(nested.details) ? nested.details : [];
  const historyCode = details.flatMap((detail) => {
    if (!detail || typeof detail !== "object") return [];
    const value = detail as Record<string, unknown>;
    if (value.field !== "body -> case_history_text") return [];
    return text(value.message).match(/^(?:Value error, )?(CASE_HISTORY_TOO_SHORT|CASE_HISTORY_TOO_LONG):/)?.[1] ?? [];
  })[0];
  const code = historyCode || text(top.code) || text(nested.code) || BY_STATUS[response.status] || (response.status >= 500 ? "SERVER" : "");
  const rawReason = text(top.reason) || text(nested.reason);
  const reason = rawReason ? (/^[A-Z][A-Z0-9_]{0,95}$/.test(rawReason) ? rawReason : "UNRECOGNIZED_REASON") : undefined;
  const safeDetails = readRefusalDetails(top.details ?? nested.details);
  const labelLines = code === "PATIENT_LABEL_AMBIGUOUS"
    ? details.flatMap((detail) => {
        if (!detail || typeof detail !== "object") return [];
        const value = detail as Record<string, unknown>;
        const line = value.line;
        const key = text(value.key);
        return text(value.source_id) && typeof line === "number" && Number.isInteger(line) && line > 0
          && /^[A-Za-z0-9_:-]{1,80}#[1-9][0-9]{0,5}#[0-9a-f]{20}$/.test(key)
          ? [{ source_id: text(value.source_id), line, key }]
          : [];
      })
    : [];
  return {
    status: response.status,
    code,
    message: text(top.message) || text(nested.message) || text(top.detail),
    messageLang: domain ? "en" : null,
    ...(reason ? { reason } : {}),
    ...(safeDetails ? { details: safeDetails } : {}),
    ...(labelLines.length ? { labelLines } : {}),
    ...(/^\d+$/.test(response.headers.get("Retry-After") ?? "") && Number(response.headers.get("Retry-After")) > 0
      ? { retryAfterSeconds: Number(response.headers.get("Retry-After")) } : {}),
  };
}

/* code: [corpus key, English fallback]. Tuples, so check-translation-keys-exist
   reads every key at its declaration (TUPLE_KEY_FILES). */
const REFUSAL_COPY: Readonly<Record<string, readonly [string, string]>> = {
  GENERATION_QUEUE_FULL: ["refusal.GENERATION_QUEUE_FULL", "The generation queue is full. Your case remains here. Try this same request again later."],
  GENERATION_CAPACITY_NOT_CONFIGURED: ["refusal.GENERATION_CAPACITY_NOT_CONFIGURED", "Generation is temporarily unavailable. Your case remains here. Contact your clinic administrator, then retry this same request."],
  CASE_HISTORY_TOO_SHORT: ["refusal.CASE_HISTORY_TOO_SHORT", "Add at least 20 words of case history."],
  CASE_HISTORY_TOO_LONG: ["refusal.CASE_HISTORY_TOO_LONG", "The case history exceeds 900 words. Shorten it before generating; it is never cut automatically."],
  CASE_HISTORY_PAYLOAD_TOO_LARGE: ["refusal.CASE_HISTORY_PAYLOAD_TOO_LARGE", "The case history is too large to send. Shorten the text before trying again."],
  PATIENT_LABEL_AMBIGUOUS: ["refusal.PATIENT_LABEL_AMBIGUOUS", "These lines start with a patient label and may contain the patient's name or another identifier. Remove every name and identifier from them and keep their clinical facts, then confirm they can be sent as written. Or generate without these lines."],
  JOB_NOT_APPROVABLE: ["refusal.JOB_NOT_APPROVABLE", "This plan cannot be approved in its current state. Review the available explanation or refresh the plan before continuing."],
  /* Client-named refinements of v2's one JOB_NOT_APPROVABLE (approval_use_case
     raises it for every approval, rejection and edit precondition): the action
     the doctor took is named, and a stale revision is said to be one. */
  EDIT_REFUSED: ["refusal.EDIT_REFUSED", "This change was not saved: the plan's current state does not accept it. Reload the plan and check the change."],
  REJECT_REFUSED: ["refusal.REJECT_REFUSED", "This plan cannot be rejected in its current state. Reload the plan to see its status."],
  APPROVAL_REVISION_STALE: ["refusal.APPROVAL_REVISION_STALE", "This plan was edited after you opened it, so it was not approved. Reload the plan and review the current version before approving."],
  CRITICAL_ACK_REQUIRED: ["refusal.CRITICAL_ACK_REQUIRED", "This plan carries a critical safety flag. Tick the acknowledgement before approving."],
  JOB_NOT_FOUND: ["refusal.JOB_NOT_FOUND", "This plan generation no longer exists for your clinic."],
  PLAN_NOT_FOUND: ["refusal.PLAN_NOT_FOUND", "The saved plan could not be found."],
  PLAN_NOT_DELIVERABLE: ["refusal.PLAN_NOT_DELIVERABLE", "The approved plan cannot be delivered in its current state."],
  PATIENT_NOT_FOUND: ["refusal.PATIENT_NOT_FOUND", "That patient is not on your list in this clinic."],
  TENANCY_VIOLATION: ["refusal.TENANCY_VIOLATION", "This record belongs to another clinic."],
  BAD_REQUEST: ["refusal.BAD_REQUEST", "This action could not be completed. Check the details and try again."],
  UNAUTHORIZED: ["refusal.UNAUTHORIZED", "Your session has ended. Sign in again, then repeat this action."],
  FORBIDDEN: ["refusal.FORBIDDEN", "Your account is not allowed to do this here."],
  NOT_FOUND: ["refusal.NOT_FOUND", "The item could not be found. Refresh the page and check your selection."],
  CONFLICT: ["refusal.CONFLICT", "The record changed, or is in a state that does not allow this. Reload it before trying again."],
  PAYLOAD_TOO_LARGE: ["refusal.PAYLOAD_TOO_LARGE", "This file is too large. Choose a smaller file."],
  VALIDATION_ERROR: ["refusal.VALIDATION_ERROR", "Some details could not be accepted. Check your entries and try again."],
  RATE_LIMITED: ["refusal.RATE_LIMITED", "Please wait a moment before trying again."],
  PATIENT_GENERATION_IN_PROGRESS: ["refusal.PATIENT_GENERATION_IN_PROGRESS", "A plan is already being generated for this patient. A run another clinician started does not appear in your Patient 360; try again once it has finished."],
  CANDIDATE_DISPATCH_UNRESOLVED: ["refusal.CANDIDATE_DISPATCH_UNRESOLVED", "The previous plan run for this patient stopped while a request to the AI model may still have been in progress. A new plan can be generated once that request can no longer be running."],
  GENERATION_COOLDOWN: ["refusal.GENERATION_COOLDOWN", "A plan was generated for this patient moments ago. Wait a little before generating again."],
  PLAN_LIMIT_EXCEEDED: ["refusal.PLAN_LIMIT_EXCEEDED", "The clinic has reached its plan generation limit."],
  SIGNED_ARTIFACT_MISMATCH: ["refusal.SIGNED_ARTIFACT_MISMATCH", "This saved plan no longer matches the version that was verified and cannot be approved. Generate a new plan for this patient. If it happens again, report it to technical support."],
  JOB_NOT_RETRYABLE: ["refusal.JOB_NOT_RETRYABLE", "This attempt cannot be resumed. Its current status is shown."],
  JOB_SUPERSEDED: ["refusal.JOB_SUPERSEDED", "A newer generation exists for this patient, so this one is not retried. Open the newer one from this patient's previous plans."],
  RETRY_LIMIT_REACHED: ["refusal.RETRY_LIMIT_REACHED", "This generation has used all its retries. Go back to the case and generate again."],
  /* The refresh admission's own refusal (rec-engine presentation_refresh_eligibility):
     the read offers a refresh only when admission would admit one, so this is
     a read that went stale before the doctor pressed the button (ASTRA-03). */
  PRESENTATION_REFRESH_NOT_ALLOWED: ["refusal.PRESENTATION_REFRESH_NOT_ALLOWED", "Plan translations cannot be prepared for this version. A generated plan gets its languages only from its own generation, and a version whose languages are all current needs no translation. Reload the plan to see its current state."],
  CLINICAL_POLICY_NOT_APPROVED: ["refusal.CLINICAL_POLICY_NOT_APPROVED", "Plan preparation is unavailable because the required clinical guidance is not ready. Contact your clinic administrator."],
  INTERNAL_ERROR: ["refusal.SERVER", "This action could not be completed just now. Check the current status before trying again."],
  BAD_GATEWAY: ["refusal.SERVER", "This action could not be completed just now. Check the current status before trying again."],
  SERVICE_UNAVAILABLE: ["refusal.SERVER", "This action could not be completed just now. Check the current status before trying again."],
  GATEWAY_TIMEOUT: ["refusal.SERVER", "This action could not be completed just now. Check the current status before trying again."],
  SERVER: ["refusal.SERVER", "This action could not be completed just now. Check the current status before trying again."],
  generic: ["refusal.generic", "This action could not be completed. Review the current status before continuing."],
};

export function refusalText(t: (key: string, fallback: string) => string, refusal: Refusal, lang?: LanguageCode): string {
  if (refusal.reason && lang) return refusalStatement(refusal.reason, refusal.details, lang, refusal.context);
  if (lang && refusal.code && !Object.hasOwn(REFUSAL_COPY, refusal.code)) return localizedRefusalCopy(REFUSAL_DETAIL_COPY.unknown, lang);
  // Callers without an explicit interface locale retain the historical HTTP
  // fallback. Review callers pass lang to get exact reason and field guidance.
  const [key, fallback] = (Object.hasOwn(REFUSAL_COPY, refusal.code) ? REFUSAL_COPY[refusal.code] : undefined) ?? REFUSAL_COPY[BY_STATUS[refusal.status] ?? ""] ?? REFUSAL_COPY.generic;
  const copy = t(key, fallback);
  return refusal.retryAfterSeconds && ["GENERATION_QUEUE_FULL", "GENERATION_CAPACITY_NOT_CONFIGURED", "CANDIDATE_DISPATCH_UNRESOLVED"].includes(refusal.code)
    ? `${copy} ${t("refusal.RETRY_AFTER_SECONDS", "Wait at least {seconds} seconds before trying again.").replace("{seconds}", String(refusal.retryAfterSeconds))}`
    : copy;
}

/** Localized machine reasons and safe validation facts. Never render arbitrary
 * server prose: it can contain a traceback or echo submitted patient content. */
export function RefusalText({ refusal, showDiagnostics = true }: { refusal: Refusal; showDiagnostics?: boolean }) {
  const { t, lang } = useLanguage();
  const knownCode = refusal.reason && Object.hasOwn(PLAN_REFUSAL_COPY, refusal.reason) ? refusal.reason
    : Object.hasOwn(REFUSAL_COPY, refusal.code) ? refusal.code : null;
  return (
    <>
      <p>{refusalText(t, refusal, lang)}</p>
      {showDiagnostics && knownCode ? (
        <details data-refusal-details="">
          {/* A native disclosure; its summary is sized as a 40px row. */}
          <summary className="cursor-pointer py-2.5 text-sm leading-5 font-medium">{localizedRefusalCopy(REFUSAL_DETAIL_COPY.response, lang)}</summary>
          <p>{localizedRefusalCopy(REFUSAL_DETAIL_COPY.code, lang)}: <code>{knownCode}</code></p>
        </details>
      ) : null}
    </>
  );
}
