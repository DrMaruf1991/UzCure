/**
 * One severity vocabulary for the three community-care roles.
 *
 * The GP's alert list translated `severity` through a map it declared inline.
 * The nurse's alert stream printed `alert.priority` straight into an uppercase
 * eyebrow, and the caregiver's red-flag list printed `alert.severity` the same
 * way — so a Russian-speaking nurse read "HIGH" and an Uzbek-speaking relative
 * read "CRITICAL" above a red flag about their own family member. A backend
 * enum that never passes through the dictionary cannot be fixed by a locale
 * file, which is why this lives in code and not in the corpus.
 *
 * The keys are the ones the GP panel already owned, so this is one vocabulary
 * moved to where three screens can reach it, not a fourth one invented.
 *
 * `null` for a value the backend did not send: the caller decides whether that
 * is `Absent` or simply nothing, and neither is the word "Unspecified" printed
 * where the server said nothing at all.
 */
type Translate = (key: string, fallback: string) => string;

const SEVERITY_KEYS: Readonly<Record<string, [string, string]>> = Object.freeze({
  critical: ["gpAlertSeverityCritical", "Critical"],
  high: ["gpAlertSeverityHigh", "High"],
  medium: ["gpAlertSeverityMedium", "Medium"],
  moderate: ["gpAlertSeverityMedium", "Medium"],
  normal: ["gpAlertSeverityNormal", "Normal"],
  routine: ["gpAlertSeverityNormal", "Normal"],
  low: ["gpAlertSeverityLow", "Low"],
});

/** Severity, in the reader's language. `null` when the server sent nothing. */
export function severityLabel(t: Translate, value: unknown): string | null {
  const raw = String(value ?? "").trim().toLowerCase();
  if (!raw) return null;
  const entry = SEVERITY_KEYS[raw];
  /* An unlisted severity is shown as the unspecified label rather than as the
     raw token: a severity added to the backend later degrades to honest words
     instead of leaking "moderate_risk" onto a caregiver's screen. */
  return entry ? t(entry[0], entry[1]) : t("gpAlertSeverityUnspecified", "Unspecified");
}

/**
 * The tone a severity may paint with. Colour is never the only encoding
 * (mandate §6.5): every caller renders `severityLabel` beside it.
 */
export function severityTone(value: unknown): "danger" | "warning" | "neutral" {
  const raw = String(value ?? "").trim().toLowerCase();
  if (raw === "critical") return "danger";
  if (raw === "high") return "warning";
  return "neutral";
}
