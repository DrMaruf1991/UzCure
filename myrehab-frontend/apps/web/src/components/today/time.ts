import type { LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import type { TodayCopy } from "./copy";

/**
 * "3h ago" in the reader's language, falling back to an absolute timestamp
 * for anything unreasonably old (>30 days, or a value that failed to parse)
 * — a triage page's whole point is telling a doctor how stale an item is, so
 * an unreadable relative time is worse than a plain date.
 *
 * Built from `copy.relativeTime`'s own translated templates rather than
 * `Intl.RelativeTimeFormat`. Measured directly in real Google Chrome:
 * `new Intl.RelativeTimeFormat('uz').format(-20, 'hour')` — and every other
 * `uz`/`uz-Latn`/`uz-Latn-UZ` tag — returns the untranslated "-20 h" because
 * Chrome ships no relative-time data for Uzbek Latin, while `uz-Cyrl` does
 * resolve correctly ("20 соат олдин"). Relying on ICU meant Uzbek Latin rows
 * — this product's primary language — read "Tasdiqlanishini kutmoqda  -20 h",
 * which a clinician can misread as a negative duration (ROOT-TRUTH review,
 * blocking #2). A doctor's own translated copy has no such per-locale
 * coverage gap, so it is used for all four locales, not patched only where
 * the browser happens to be missing data.
 */
export function relativeTime(
  lang: LanguageCode,
  copy: TodayCopy,
  value: string | null | undefined,
  nowMs?: number,
): string {
  if (!value) return "";
  const then = new Date(value).getTime();
  if (!Number.isFinite(then)) return "";
  // `nowMs` defaults to the browser clock, but every caller on this page
  // passes `today.generated_at` (the server's own clock) when it is
  // available. A doctor's machine running fast or slow must never render a
  // past clinical event as if it were in the future — the ROOT-TRUTH review
  // reproduced "через 7 часов" / "7 соатдан сўнг" from exactly this skew.
  const reference = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
  const diffMs = then - reference;
  const diffMinutes = Math.round(diffMs / 60000);
  // occurred_at is always a past event; clamp any apparent future (clock
  // skew, or a `reference` that is itself slightly stale) to "just now"
  // rather than rendering a nonsensical future tense.
  const minutesAgo = Math.abs(Math.min(diffMinutes, 0));
  if (minutesAgo > 60 * 24 * 30) return formatDateTime(lang, value);
  if (minutesAgo === 0) return copy.relativeTime.justNow;
  if (minutesAgo < 60) return copy.relativeTime.minutesAgo(minutesAgo);
  const hoursAgo = Math.round(minutesAgo / 60);
  if (hoursAgo < 24) return copy.relativeTime.hoursAgo(hoursAgo);
  const daysAgo = Math.round(hoursAgo / 24);
  return copy.relativeTime.daysAgo(daysAgo);
}

export function waitingHoursLabel(
  hours: number | null | undefined,
  waitingWord: string,
  units: { hour: string; day: string },
): string | null {
  if (typeof hours !== "number" || !Number.isFinite(hours) || hours < 0) return null;
  if (hours < 1) return null;
  // A space between the number and its unit is required in every locale this
  // page ships — uz/uz-Cyrl rendered "20соат" with none (ROOT-TRUTH review
  // non-blocking #2).
  if (hours < 24) return `${waitingWord} ${hours} ${units.hour}`;
  const days = Math.floor(hours / 24);
  return `${waitingWord} ${days} ${units.day}`;
}
