/**
 * Relative time in the reader's language. Every count here is a counted
 * message (lib/i18n/counted.ts, root CG): the old `countedLabel` that glued a
 * number to a noun picked from a "many"-based key was one of four duplicate
 * count mechanisms and is gone.
 */
import { fill, type LanguageCode, type Translate } from "./index";
import { counted } from "./counted";
import { parseDateValue } from "./datetime";

// `fill` is re-exported for callers that place a value inside a full sentence.
export { fill };

/**
 * A timestamp, in the reader's language, as "just now" / "N minutes ago" /
 * "N hours ago" / "N days ago" — the buckets `be/app/api/endpoints/doctor/
 * common.py::_humanize_relative_time` uses server-side, reproduced here so a
 * client that already HAS the ISO timestamp (`last_activity_at`) does not
 * have to show the server's own English words in every locale.
 *
 * THE DEFECT THIS CLOSES (root-truth review, F6-patients round 1):
 * doctor-patients.tsx rendered `row.last_activity_label` verbatim — English
 * text the server built for humans, not a value meant to cross a locale
 * boundary. Rendered in `ru` it showed "3 days ago" / "N/A" untranslated.
 *
 * `Intl.RelativeTimeFormat` is NOT used here: measured in Chrome 151 (the
 * same failure `formatDateTime`'s doc comment records for month/weekday
 * names), `new Intl.RelativeTimeFormat('uz').format(-3, 'day')` returns the
 * CLDR-root fallback `"-3 d"`, not Uzbek — there is no locale tag that gets
 * real Uzbek Latin grammar out of it. `uz-Cyrl` does carry real data, but
 * transliterating a Cyrillic sentence to Latin word-by-word is not a
 * transliteration Chrome offers either, so the four bucket phrases are
 * written out directly (the same policy `UZ_MONTHS`/`UZ_WEEKDAYS` already
 * apply) and counted through lib/i18n/counted.ts.
 *
 * Returns `null` for a missing/unparseable timestamp — callers render
 * `<Absent>`, never an invented "N/A" (the server's own placeholder for the
 * same case, which is exactly what the review flagged as wrong to show the
 * user unlocalised).
 */
export function relativeTimeLabel(
  t: Translate,
  lang: LanguageCode,
  value: string | number | Date | null | undefined,
  nowMs: number = Date.now(),
): string | null {
  const date = parseDateValue(value);
  if (!date) return null;
  const seconds = Math.max(Math.round((nowMs - date.getTime()) / 1000), 0);
  if (seconds < 60) return t("relTimeJustNow", "Just now");
  if (seconds < 3600) {
    return counted(t, lang, "relTimeMinutesAgo", Math.floor(seconds / 60));
  }
  if (seconds < 86400) {
    return counted(t, lang, "relTimeHoursAgo", Math.floor(seconds / 3600));
  }
  return counted(t, lang, "relTimeDaysAgo", Math.floor(seconds / 86400));
}
