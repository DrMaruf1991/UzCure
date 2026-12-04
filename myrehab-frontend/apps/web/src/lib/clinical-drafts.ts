/**
 * EVERY CLINICAL DRAFT THIS TAB KEEPS, IN ONE PLACE (N4 / EX-1).
 *
 * Unsent clinical text is kept in sessionStorage so a refresh or an expired
 * session does not destroy minutes of a doctor's typing: the intake draft,
 * the case-recovery backup, open plan-editor drafts and the pending Generate
 * intents. Each is bound to the account and clinic that wrote it (`scope`,
 * `${userId}:${clinicSlug}`) and is read back only for that scope. The intake
 * draft was keyed by patient id alone, so after a sign-out the next account in
 * the tab that bound the same patient id (another clinic's patient ids overlap)
 * was handed the previous doctor's clinical text.
 *
 * A successful sign-out removes them all (lib/api.ts, POST /auth/logout). An
 * expired session (401) does not: that is the same doctor coming back, and the
 * scope check keeps anyone else from reading it.
 */
export const INTAKE_DRAFT_KEY = "uzcure.intakeDraft";
export const CASE_RECOVERY_BACKUP_KEY = "uzcure.caseRecoveryBackup";
/** Prefix of an unsaved plan-editor draft: `${prefix}${scope}:${page}:${editor id}`. */
export const PLAN_DRAFT_PREFIX = "uz.plan-draft:";
/** The pending Generate intent; per-intent rows are `${key}:${scope}:${fingerprint}`. */
export const GENERATION_INTENT_KEY = "uzcure.generationIntent";

/** Whose drafts these are. Empty when no account is known: such a draft is never restored. */
export function draftScope(userId: number | null | undefined, clinicSlug: string | null | undefined): string {
  return userId !== null && userId !== undefined && clinicSlug ? `${userId}:${clinicSlug}` : "";
}

const isClinicalDraftKey = (key: string): boolean =>
  key === INTAKE_DRAFT_KEY ||
  key === CASE_RECOVERY_BACKUP_KEY ||
  key === GENERATION_INTENT_KEY ||
  key.startsWith(`${GENERATION_INTENT_KEY}:`) ||
  key.startsWith(PLAN_DRAFT_PREFIX);

/** Remove every clinical draft from this tab's sessionStorage (sign-out). */
export function clearClinicalDrafts(): void {
  if (typeof window === "undefined") return;
  try {
    const storage = window.sessionStorage;
    const keys: string[] = [];
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (key !== null && isClinicalDraftKey(key)) keys.push(key);
    }
    for (const key of keys) storage.removeItem(key);
  } catch {
    /* storage unavailable: nothing was kept */
  }
}
