/**
 * The unsent case history survives a refresh; it does not survive the tab.
 *
 * A rehabilitation case history is minutes of a clinician's typing, and the
 * intake screen kept it in component state alone. A refresh, a browser restart
 * prompt, an accidental back-then-forward — anything that re-created the
 * document — discarded all of it silently, and the old load-failure retry
 * called `location.reload()`, so recovering from a failed fetch destroyed the
 * draft as part of recovering.
 *
 * sessionStorage, not localStorage, and the difference is the point. This is
 * decrypted clinical text about a named patient. sessionStorage is scoped to
 * the one tab and is gone when that tab closes, so a refresh keeps the doctor
 * where they were while a shared clinic PC does not hand the next user a draft.
 * localStorage would keep it until something explicitly deleted it.
 *
 * The draft is BOUND TO A PATIENT ID and is restored only when the same patient
 * is bound again. That is the same rule the composer's patient-change reset
 * enforces in memory: a case history belongs to exactly one patient, and a
 * restore that ignored which patient it was written for would reintroduce the
 * wrong-patient defect through the back door.
 *
 * It is not in lib/storage-keys.ts on purpose. That module holds PREFERENCES —
 * language, theme, clinic scope — each with a retired name to migrate from and
 * a lifetime measured in months. This has no legacy name, no migration, and a
 * lifetime of one unsent form.
 */
import { INTAKE_DRAFT_KEY } from "@/lib/clinical-drafts";

/* BOUND TO AN ACCOUNT TOO (N4 / EX-1). Keyed by patient id alone, the draft was
   handed to whichever account next bound that patient id in this tab — after a
   sign-out, another doctor, or another clinic whose patient ids overlap. It is
   now read back only for the `scope` (`${userId}:${clinicSlug}`) that wrote it,
   a draft without one is never restored, and sign-out removes it
   (lib/clinical-drafts.ts). */
const DRAFT_KEY = INTAKE_DRAFT_KEY;

/**
 * The attached document is deliberately NOT part of this.
 *
 * `document_id` is a real server-side record and would survive a refresh, but
 * the list of attachments that explains it does not — ComposerAttachments holds
 * its own file list in component state. Restoring the id alone would put
 * "Documents attached" on the readiness checklist above an empty attachment
 * list, which is the screen asserting something it cannot show. Re-attaching is
 * one click; a checklist that lies is not recoverable.
 */
export type IntakeDraft = {
  patientId: number;
  /** The account and clinic that wrote it (lib/clinical-drafts draftScope). */
  scope: string;
  history: string;
  gender: string;
  language: string;
  submittedJobId?: string;
  submittedScope?: string;
};

export function readDraft(patientId: number, scope: string): IntakeDraft | null {
  if (typeof window === "undefined" || !scope) return null;
  try {
    const raw = window.sessionStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<IntakeDraft>;
    if (parsed.patientId !== patientId || parsed.scope !== scope) return null;
    return {
      patientId,
      scope,
      history: typeof parsed.history === "string" ? parsed.history : "",
      gender: typeof parsed.gender === "string" ? parsed.gender : "",
      language: typeof parsed.language === "string" ? parsed.language : "",
      ...(typeof parsed.submittedJobId === "string" && parsed.submittedJobId.trim()
        && typeof parsed.submittedScope === "string" && parsed.submittedScope
        ? { submittedJobId: parsed.submittedJobId, submittedScope: parsed.submittedScope } : {}),
    };
  } catch {
    // Private mode and blocked storage both throw on access. A draft that
    // cannot be read is a draft that was never there; it must not take the
    // screen down with it.
    return null;
  }
}

export function writeDraft(draft: IntakeDraft): void {
  if (typeof window === "undefined") return;
  try {
    // Nothing typed is nothing to keep, and an empty record would otherwise
    // outlive a submit and read as a restorable draft on the next visit.
    if (!draft.scope) return; // no known account: nothing is kept for nobody
    if (!draft.history.trim()) {
      /* ONLY THIS PATIENT'S SLOT. The slot is shared, and an empty form for
         patient B used to delete patient A's kept case — the one a held run
         sends the doctor back to (Astra challenge 2026-09-05, reproduced). */
      if (readDraft(draft.patientId, draft.scope)) window.sessionStorage.removeItem(DRAFT_KEY);
      return;
    }
    window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  } catch {
    /* storage unavailable — the draft simply does not outlive this render */
  }
}

export function clearDraft(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    /* storage unavailable — nothing to clear */
  }
}
