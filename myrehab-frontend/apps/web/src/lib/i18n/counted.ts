/**
 * THE ONE COUNTED-MESSAGE MECHANISM (root CG, 2026-10-12).
 *
 * A number and the words it counts are ONE message, written whole for every
 * plural category the language has, and this module is the only place that
 * chooses which one to show. Before it, four separate mechanisms joined a
 * number to its noun and each got a language wrong:
 *
 *   - `countOf` / `unitOf` / `headCount` in plan-workspace.tsx and
 *     `countedLabel` in lib/i18n/plural.ts glued `n + " " + noun`, picking the
 *     noun from a key whose base entry was the "many" form;
 *   - JSX put a tile TITLE beside a number: `{phases.length} {c.tilePhases}`
 *     rendered "3 Босқичлар / 5 Машқлар / 11 Дорилар" in uz-Cyrl (Uzbek keeps
 *     the noun singular after a numeral);
 *   - templates such as "{n} sets", "{n} days overdue", "{range}-ҳафталар"
 *     put a number before a noun with no form chosen at all ("1 sets",
 *     "2-3-ҳафталар");
 *   - copy functions spelled their own rule (`n === 1 ? "" : "s"`).
 *
 * The rule now lives in the messages, not in code:
 *
 *   en       one (exactly 1) · other
 *   ru       one (1, 21, 31 …, not 11) · few (2-4, 22-24 …, not 12-14) ·
 *            many (0, 5-20, 25-30 …) · other (fractions)
 *   uz       one · other — and the noun is SINGULAR in both (Uzbek does not
 *   uz-Cyrl  inflect a noun after a numeral; check-locale-integrity refuses a
 *            plural -лар/-lar after a number in either script)
 *
 * A counted message is a corpus key family (`key.one`, `key.few`, `key.many`,
 * `key.other`, each a whole phrase with `{n}`) or, in a TypeScript copy
 * table, a `Counted` object of the same shape. scripts/check-count-agreement
 * refuses a number placed beside translated text anywhere else, and a key
 * family that lacks a category its language requires.
 */
import { formatNumber } from "./datetime";
import { fill, type LanguageCode } from "./index";

/** Any corpus lookup that takes a fallback (the hook's `t`, a test's dictionary). */
type Lookup = (key: string, fallback: string) => string;

export type PluralCategory = "one" | "few" | "many" | "other";

/** One counted phrase in one language: a whole message per category, each with `{n}`. */
export type Counted = Readonly<{ one?: string; few?: string; many?: string; other: string }>;

/** The categories each language's messages must carry (CLDR cardinal rules). */
export const REQUIRED_CATEGORIES: Readonly<Record<LanguageCode, readonly PluralCategory[]>> = {
  en: ["one", "other"],
  ru: ["one", "few", "many", "other"],
  uz: ["one", "other"],
  "uz-Cyrl": ["one", "other"],
};

/** CLDR cardinal category of `count` in `lang`. A non-integer is `other` everywhere. */
export function pluralCategory(lang: LanguageCode, count: number): PluralCategory {
  if (!Number.isFinite(count) || !Number.isInteger(count)) return "other";
  const n = Math.abs(count);
  if (lang === "ru") {
    const mod10 = n % 10;
    const mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return "one";
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return "few";
    return "many";
  }
  return n === 1 ? "one" : "other";
}

/** CLDR plural ranges: English is always `other`; Russian and Uzbek take the end's category. */
function rangeCategory(lang: LanguageCode, to: number): PluralCategory {
  return lang === "en" ? "other" : pluralCategory(lang, to);
}

function messageFor(message: Counted, category: PluralCategory): string {
  return message[category] ?? message.other;
}

function numeric(value: number | string): number {
  return typeof value === "number" ? value : Number(String(value).trim().replace(",", "."));
}

function shown(lang: LanguageCode, value: number | string): string {
  const n = numeric(value);
  return Number.isFinite(n) ? formatNumber(lang, n) : String(value);
}

/** The phrase for `count`, with `{n}` the count in the reader's number format. */
export function countedText(lang: LanguageCode, message: Counted, count: number | string, values: Record<string, string | number> = {}): string {
  return fill(messageFor(message, pluralCategory(lang, numeric(count))), { ...values, n: shown(lang, count) });
}

/** The phrase for a range "from–to" (a phase spanning weeks 2–3). */
export function countedRangeText(lang: LanguageCode, message: Counted, from: number | string, to: number | string, values: Record<string, string | number> = {}): string {
  return fill(messageFor(message, rangeCategory(lang, numeric(to))), { ...values, n: `${shown(lang, from)}–${shown(lang, to)}` });
}

/** The phrase split around its number, so a screen can set the number apart (the head's figures). */
export function countedParts(lang: LanguageCode, message: Counted, count: number | string, values: Record<string, string | number> = {}): { before: string; number: string; after: string } {
  const template = messageFor(message, pluralCategory(lang, numeric(count)));
  const at = template.indexOf("{n}");
  const number = shown(lang, count);
  if (at < 0) return { before: fill(template, values), number: "", after: "" };
  return { before: fill(template.slice(0, at), values), number, after: fill(template.slice(at + 3), values) };
}

/** A corpus key family (`key.one`, `key.few`, `key.many`, `key.other`) as one counted message.
 * Only the categories `lang` requires are read: a language that has no `few`
 * or `many` is never asked for them, so the missing-translation recorder
 * (`__uzcureMissingTranslations`) does not report `planFactCountLower.few`
 * for Uzbek, whose messages are complete at one/other (Astra F10, 2026-10-17). */
export function corpusCounted(t: Lookup, key: string, lang?: LanguageCode): Counted {
  const other = t(`${key}.other`, "");
  const wanted: readonly PluralCategory[] = lang ? REQUIRED_CATEGORIES[lang] : ["one", "few", "many", "other"];
  const read = (category: PluralCategory) => (wanted.includes(category) ? t(`${key}.${category}`, "") || undefined : undefined);
  return { one: read("one"), few: read("few"), many: read("many"), other: other || `{n} ${key}` };
}

/** The phrase for `count` from a corpus key family. */
export function counted(t: Lookup, lang: LanguageCode, key: string, count: number | string, values: Record<string, string | number> = {}): string {
  return countedText(lang, corpusCounted(t, key, lang), count, values);
}

/** The phrase for a range from a corpus key family. */
export function countedRange(t: Lookup, lang: LanguageCode, key: string, from: number | string, to: number | string, values: Record<string, string | number> = {}): string {
  return countedRangeText(lang, corpusCounted(t, key, lang), from, to, values);
}

/* A COPY TABLE'S COUNTED ENTRY. Copy tables written per language (lib/*-copy.ts)
   kept counts as functions with their own plural rule (`n === 1 ? "" : "s"`,
   a private Russian `ruCountForm`). `counter` is that function, built on this
   module: the language is bound once, the message is checked for the
   categories the language needs (by type here, and by test-count-render for
   every table), and the number is formatted for the reader. */
type RussianMessage = Readonly<{ one: string; few: string; many: string; other: string }>;
type TwoFormMessage = Readonly<{ one: string; other: string }>;
export type CountFn = ((count: number | string, values?: Record<string, string | number>) => string) & { readonly lang: LanguageCode; readonly message: Counted };
export function counter(lang: "ru", message: RussianMessage): CountFn;
export function counter(lang: "en" | "uz" | "uz-Cyrl", message: TwoFormMessage): CountFn;
export function counter(lang: LanguageCode, message: Counted): CountFn {
  const fn = (count: number | string, values: Record<string, string | number> = {}) => countedText(lang, message, count, values);
  return Object.assign(fn, { lang, message });
}
