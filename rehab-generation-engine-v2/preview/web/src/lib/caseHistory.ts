// The product's case-history rule (owner, 2026-09-29): 20 to 900 words, never truncated.
// Backend: app/features/plan_generation/domain/case_history_limits.py (len(text.split())).
// Frontend: myrehab-frontend apps/web/src/lib/case-history.ts — the same count, reproduced here.
export const CASE_HISTORY_MIN_WORDS = 20;
export const CASE_HISTORY_MAX_WORDS = 900;

/** Python str.split(): Unicode White_Space plus the information separators U+001C–U+001F. */
export function caseHistoryWordCount(value: string): number {
  return value.split(/[\p{White_Space}\u001c-\u001f]+/u).filter(Boolean).length;
}

export type CaseHistoryState = "too_short" | "ok" | "too_long";

export function caseHistoryState(value: string): CaseHistoryState {
  const words = caseHistoryWordCount(value);
  if (words < CASE_HISTORY_MIN_WORDS) return "too_short";
  if (words > CASE_HISTORY_MAX_WORDS) return "too_long";
  return "ok";
}
