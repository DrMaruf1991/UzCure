/**
 * Dates and numbers, in the language the doctor chose.
 *
 * Two measured problems this exists to solve.
 *
 * 1. Chrome ships no Uzbek Latin calendar data. Measured in Chrome 151:
 *    `toLocaleString('uz', { month: 'short' })` returns `"M08"` — the CLDR root
 *    fallback — and `{ weekday: 'long' }` returns `"Wed"`. Every `uz` tag
 *    behaves the same (`uz`, `uz-Latn`, `uz-Latn-UZ`), so there is no tag we can
 *    pass to get out of it. Uzbek Latin is this product's primary language; a
 *    rehabilitation plan dated "M08 26" is not a plan a clinician can file.
 *
 * 2. Half the call sites passed no locale at all, so the dates followed the
 *    browser rather than the app. A doctor who sets the app to Uzbek on a
 *    Russian-language workstation was shown Russian dates.
 *
 * Uzbek Latin and Uzbek Cyrillic are one language in two scripts: same word
 * order, same 24-hour clock, same digit grouping. So Cyrillic's CLDR data
 * carries the *structure* for both, and only the month and weekday names are
 * substituted. That keeps one source of truth for ordering and separators
 * instead of hand-rolling a date library.
 */
import type { LanguageCode } from './index';

/** Authentic CLDR Uzbek Latin names (ICU 78.3), not transliterated by hand. */
const UZ_MONTHS = {
  long: ['Yanvar', 'Fevral', 'Mart', 'Aprel', 'May', 'Iyun',
         'Iyul', 'Avgust', 'Sentabr', 'Oktabr', 'Noyabr', 'Dekabr'],
  short: ['Yan', 'Fev', 'Mar', 'Apr', 'May', 'Iyn',
          'Iyl', 'Avg', 'Sen', 'Okt', 'Noy', 'Dek'],
  narrow: ['Y', 'F', 'M', 'A', 'M', 'I', 'I', 'A', 'S', 'O', 'N', 'D'],
} as const;

/** Sunday-first, matching `Date.getUTCDay()` and the `en-US` weekday order. */
const UZ_WEEKDAYS = {
  long: ['yakshanba', 'dushanba', 'seshanba', 'chorshanba', 'payshanba', 'juma', 'shanba'],
  short: ['Yak', 'Dush', 'Sesh', 'Chor', 'Pay', 'Jum', 'Shan'],
  narrow: ['Y', 'D', 'S', 'C', 'P', 'J', 'S'],
} as const;

const EN_WEEKDAY_ORDER = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/**
 * The tag to hand Intl. Uzbek Latin borrows Cyrillic's structure because
 * Chrome has no data of its own for it; the names are replaced afterwards.
 */
function intlLocale(lang: LanguageCode): string {
  return lang === 'uz' ? 'uz-Cyrl' : lang;
}

/** Accepts what the API actually sends: an ISO string, epoch ms, or a Date. */
function toDate(value: string | number | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** `toDate`, exported for callers outside this module that need the same
 *  lenient parsing (e.g. `relativeTimeLabel` in `./plural`) without
 *  duplicating the ISO/epoch-ms/Date acceptance rule. */
export function parseDateValue(value: string | number | Date | null | undefined): Date | null {
  return toDate(value);
}

/**
 * Which month and weekday this instant falls on *in the formatter's time zone* —
 * so a `timeZone` option cannot desynchronise the substituted name from the
 * printed day number.
 */
function calendarIndices(date: Date, timeZone?: string): { month: number; weekday: number } {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone, month: 'numeric', weekday: 'short' })
    .formatToParts(date);
  const month = Number(parts.find((p) => p.type === 'month')?.value ?? NaN) - 1;
  const weekday = EN_WEEKDAY_ORDER.indexOf(parts.find((p) => p.type === 'weekday')?.value ?? '');
  return { month, weekday };
}

type NameWidth = 'long' | 'short' | 'narrow';

function isNameWidth(value: unknown): value is NameWidth {
  return value === 'long' || value === 'short' || value === 'narrow';
}

/**
 * A date or time in the chosen language.
 *
 * Returns `''` for a missing or unparseable value — callers render dashes and
 * placeholders themselves, and an empty string never reads as a real date.
 */
export function formatDateTime(
  lang: LanguageCode,
  value: string | number | Date | null | undefined,
  options: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', year: 'numeric' },
): string {
  const date = toDate(value);
  if (!date) return '';

  const formatter = new Intl.DateTimeFormat(intlLocale(lang), options);
  if (lang !== 'uz') return formatter.format(date);

  /*
   * `dateStyle` picks its own field widths instead of naming `month`/
   * `weekday` explicitly, so reading only `options.month`/`options.weekday`
   * here always saw `undefined` for any dateStyle caller and skipped
   * substitution — the caller got the untouched Cyrillic-structure output,
   * e.g. Uzbek Latin "Previous plans" showing "10 сент, 2026" (trace
   * i18n:uz-datestyle-month, doctor-plans-gate.tsx). formatToParts still
   * emits real 'month'/'weekday' parts for a dateStyle-based formatter; what
   * was missing was the WIDTH to look up in UZ_MONTHS/UZ_WEEKDAYS.
   *
   * CLDR's dateStyle widths (verified against Chrome's en-US output, which
   * is locale-structure-independent): 'full' spells out both the weekday and
   * the month ("Thursday, September 10, 2026"); 'long' spells out the month
   * only ("September 10, 2026"); 'medium' abbreviates the month and has no
   * weekday ("Sep 10, 2026"); 'short' is fully numeric ("9/10/26") — no
   * month or weekday NAME is ever printed, so nothing must be substituted or
   * a numeral would be overwritten with a word.
   */
  const dateStyleMonthWidth: NameWidth | null =
    options.dateStyle === 'full' || options.dateStyle === 'long'
      ? 'long'
      : options.dateStyle === 'medium'
        ? 'short'
        : null;
  const dateStyleWeekdayWidth: NameWidth | null = options.dateStyle === 'full' ? 'long' : null;
  const monthWidth = isNameWidth(options.month) ? options.month : dateStyleMonthWidth;
  const weekdayWidth = isNameWidth(options.weekday) ? options.weekday : dateStyleWeekdayWidth;
  // A numeric month needs no name, so there is nothing to substitute.
  if (!monthWidth && !weekdayWidth) return formatter.format(date);

  const { month, weekday } = calendarIndices(date, options.timeZone);
  return formatter
    .formatToParts(date)
    .map((part) => {
      if (part.type === 'month' && monthWidth && month >= 0) return UZ_MONTHS[monthWidth][month];
      if (part.type === 'weekday' && weekdayWidth && weekday >= 0) return UZ_WEEKDAYS[weekdayWidth][weekday];
      return part.value;
    })
    .join('');
}

/** A number in the chosen language: `1 234,5` for both Uzbek scripts. */
export function formatNumber(
  lang: LanguageCode,
  value: number | null | undefined,
  options?: Intl.NumberFormatOptions,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '';
  return new Intl.NumberFormat(intlLocale(lang), options).format(value);
}

/** A bare four-digit year, as some source fields send when only the year is known. */
const YEAR_ONLY = /^\d{4}$/;

/**
 * A date that may be a full date/time OR just a bare year — the shape older
 * journal entries and similar partial-provenance fields actually send.
 *
 * `formatDateTime` fabricated "1 Jan, 2022" out of a `pub_date` of "2022"
 * (SR-MYHUB-FE): a doctor reads that as "published January 1st", not "we only
 * know the year". Routing a year through `formatNumber` with its DEFAULT
 * options is not the fix either — `formatNumber` applies digit grouping, so
 * "2022" becomes "2,022" (en) / "2 022" (ru/uz), which a doctor reads as a
 * quantity, not a year. A year is never grouped in any of this product's four
 * locales, so `useGrouping: false` is passed unconditionally here — this is
 * the ONE place a year-only value should ever be formatted; call this
 * instead of `formatDateTime`/`formatNumber` directly wherever a value may be
 * year-only (journal `pub_date` today; any future partial-date field).
 */
export function formatPartialDate(
  lang: LanguageCode,
  value: string | number | Date | null | undefined,
  options?: Intl.DateTimeFormatOptions,
): string {
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (YEAR_ONLY.test(trimmed)) return formatNumber(lang, Number(trimmed), { useGrouping: false });
  }
  return formatDateTime(lang, value, options);
}
