"use client";

/**
 * Four-language UI state: English, Uzbek (Latin), Russian, Uzbek (Cyrillic).
 *
 * This is a native port of the contract in the legacy src/js/app/i18n.js, not a
 * new scheme, so a user who switched language in the HTML app keeps that choice
 * when they land in the React workspace:
 *
 *   - the same stored choice, now under `uzcure.lang`; a legacy `myrehab_lang`
 *     value is migrated on first read (see lib/storage-keys.ts)
 *   - the same four codes, `en` / `uz` / `ru` / `uz-Cyrl`
 *   - the same fallback rule: a missing key falls back to English, then to the
 *     key itself, so a partially-translated screen degrades to readable English
 *     instead of blanking
 *   - `document.documentElement.lang` is kept in step, so screen readers and
 *     `:lang()` styling follow the choice
 *
 * The ~840KB corpus is fetched per language on demand, exactly as the legacy app
 * did. The handful of keys the shell itself renders are bundled (see chrome.ts)
 * so navigation is never briefly English before the corpus lands.
 *
 * State lives in a module-level store read through useSyncExternalStore rather
 * than in component state: the language is a document-wide fact, and this keeps
 * React 19's `set-state-in-effect` rule satisfied while letting every subscriber
 * repaint together.
 */
import { createContext, useCallback, useContext, useSyncExternalStore } from "react";

import { chromeMessages } from "./chrome";
import { STORAGE_KEYS, readMigrated, writeKey } from "@/lib/storage-keys";

export const LANGUAGES = [
  { code: "en", label: "English", short: "EN" },
  { code: "uz", label: "O'zbekcha", short: "UZ" },
  { code: "ru", label: "Русский", short: "RU" },
  { code: "uz-Cyrl", label: "Ўзбекча", short: "ЎЗ" },
] as const;

export type LanguageCode = (typeof LANGUAGES)[number]["code"];

const CODES = LANGUAGES.map((l) => l.code) as readonly string[];
// The canonical key is uzcure.lang. readMigrated carries an existing
// "myrehab_lang" value across on first read, so no reader loses the language
// they chose; see lib/storage-keys.ts for why a plain rename is unsafe here.
const STORAGE_KEY = STORAGE_KEYS.language;
const DEFAULT: LanguageCode = "en";

export function isLanguageCode(value: unknown): value is LanguageCode {
  return typeof value === "string" && CODES.includes(value);
}

/* ------------------------------------------------------------------ store -- */

type Snapshot = { lang: LanguageCode; messages: Record<string, string>; ready: boolean; corpusReady: boolean; failedLanguage: LanguageCode | null };
/** A generated document can use its recorded language without changing app chrome. */
export const ScopedLanguageContext = createContext<Snapshot | null>(null);
export type LocaleScope = "public" | "workspace";

let snapshot: Snapshot = { lang: DEFAULT, messages: chromeMessages[DEFAULT] ?? {}, ready: false, corpusReady: false, failedLanguage: null };
// Public pages own their small, purpose-built four-language dictionary in
// public-copy.ts. Loading a 200–314 KB workspace corpus there used bandwidth,
// parse time, and memory without resolving a single public-page string.
let scope: LocaleScope = "public";
const listeners = new Set<() => void>();
/** Full corpora already fetched, keyed by language. */
const loaded = new Map<string, Record<string, string>>();
const loading = new Map<string, Promise<void>>();
/** Languages whose corpus failed to load; asking for one again retries it. */
const failed = new Set<LanguageCode>();
/** The language last asked for, which a switch renders only once its corpus is in. */
let requestedLanguage: LanguageCode = DEFAULT;
// The account's language, adopted from session-context; navigation falls back to it.
let accountLanguage: LanguageCode | null = null;
let languageRequest = 0;

function emit() {
  for (const listener of listeners) listener();
}

/**
 * Product names that stay in English in every language.
 *
 * "MyHub" and "MDT" are product/navigation names, not descriptions, so they are
 * read the same way by an Uzbek, Russian or English clinician. Translating or
 * transliterating them ("МДТ", "Мой хаб") would fragment one product name into
 * four and break recognition across a care team that mixes languages.
 *
 * The exception is deliberately narrow: it covers only the keys where these
 * words act as the label itself. Everything *inside* those areas — page copy,
 * submenu items, buttons, filters, notifications, hints — stays fully localized,
 * which is why `inboxOpenMdt` ("Открыть MDT") and `mdtHeroTitle`
 * ("Консилиум / MDT") are not listed here.
 *
 * Enforced at the single resolution point below rather than per page, so nav,
 * breadcrumbs, responsive menus, search and accessibility labels cannot drift
 * apart, and a future corpus edit cannot silently translate them. The build
 * guard `check-brand-term-integrity.mjs` fails if a corpus disagrees.
 */
export /** Keys served in English (or as the key) to a non-English reader, by language: the
 * four-language certification gates check literal keys at build time; this records
 * the dynamic ones at runtime, once per key and language, readable by tests and
 * audits as `window.__uzcureMissingTranslations`. */
const missingTranslations: Record<string, string[]> = {};
export function noteMissingTranslation(key: string, lang: string): void {
  const list = (missingTranslations[lang] ??= []);
  if (list.includes(key)) return;
  list.push(key);
  if (typeof window !== "undefined") (window as unknown as { __uzcureMissingTranslations?: Record<string, string[]> }).__uzcureMissingTranslations = missingTranslations;
  if (process.env.NODE_ENV !== "production") console.warn(`[i18n] no ${lang} text for "${key}"; English served`);
}
export function missingTranslationsSnapshot(): Readonly<Record<string, readonly string[]>> { return missingTranslations; }

const PROTECTED_BRAND_TERMS: Readonly<Record<string, string>> = Object.freeze({
  newsTitle: "MyHub",
  inboxTabMdt: "MDT",
  mdt: "MDT",
  mdtTitle: "MDT",
  mobMDT: "MDT",
});

function messagesFor(lang: LanguageCode): Record<string, string> {
  // A fetched corpus supersedes the bundled chrome subset for the same language;
  // the protected product names supersede both.
  return { ...(loaded.get(lang) ?? chromeMessages[lang] ?? {}), ...PROTECTED_BRAND_TERMS };
}

/**
 * Point `html lang` at the chosen language.
 *
 * Until a corpus resolves, `t()` returns the English fallback, and claiming a
 * language over that text is what WCAG 3.1.1 forbids (measured on production
 * as a ~1.5s window where lang="uz" sat above "Your caregiver workspace is
 * ready."). Two things keep the claim true:
 *   - a switch keeps the current language until the new corpus is in
 *     (`setLanguage`), so the attribute and the text change together;
 *   - on first load every workspace route's content waits in LocaleBoundary,
 *     so only the bundled chrome (chrome.ts, all four languages) is painted
 *     under the claim.
 */
function applyDocumentLang(lang: LanguageCode) {
  if (typeof document === "undefined") return;
  document.documentElement.lang = lang;
}

function setSnapshot(lang: LanguageCode, ready = snapshot.ready) {
  snapshot = {
    lang,
    messages: messagesFor(lang),
    ready,
    corpusReady: loaded.has(lang),
    failedLanguage: failed.has(requestedLanguage) ? requestedLanguage : null,
  };
  emit();
}

function importCorpus(lang: LanguageCode): Promise<{ default: Record<string, string> }> {
  switch (lang) {
    case "uz":
      return import("@/locales/uz.json");
    case "ru":
      return import("@/locales/ru.json");
    case "uz-Cyrl":
      return import("@/locales/uz-Cyrl.json");
    default:
      return import("@/locales/en.json");
  }
}

/**
 * Fetch a language's full corpus once. A failed fetch is not cached, so a later
 * switch retries; the UI stays on the bundled chrome plus the English fallback
 * in the meantime rather than showing raw keys.
 */
function hydrate(lang: LanguageCode): Promise<void> {
  if (loaded.has(lang)) return Promise.resolve();
  const inFlight = loading.get(lang);
  if (inFlight) return inFlight;
  failed.delete(lang);
  if (requestedLanguage === lang) setSnapshot(snapshot.lang);
  const promise = importCorpus(lang)
    .then((module) => {
      loaded.set(lang, module.default ?? (module as unknown as Record<string, string>));
      loading.delete(lang);
      // The corpus is in: the body can now be rendered in this language, so
      // the attribute may finally claim it.
      if (snapshot.lang === lang) {
        applyDocumentLang(lang);
        setSnapshot(lang, true);
      }
    })
    .catch(() => {
      loading.delete(lang);
      failed.add(lang);
      if (requestedLanguage === lang) setSnapshot(snapshot.lang);
    });
  loading.set(lang, promise);
  return promise;
}

export function cachedLanguageMessages(lang: LanguageCode): Record<string, string> | null {
  return loaded.get(lang) ?? null;
}

export async function loadLanguageMessages(lang: LanguageCode): Promise<Record<string, string>> {
  await hydrate(lang);
  const messages = loaded.get(lang);
  if (!messages) throw new Error('Language corpus unavailable');
  return messages;
}

export function setLanguage(lang: LanguageCode) {
  // writeKey swallows a blocked-storage throw and reports it, so the choice
  // still applies for this session when persistence is unavailable.
  writeKey(STORAGE_KEY, lang);
  applyLanguage(lang);
}

function applyLanguage(lang: LanguageCode) {
  const request = ++languageRequest;
  requestedLanguage = lang;
  // Keep the current complete language while the replacement corpus loads.
  // A language change must not briefly substitute English or remount a draft.
  if (scope === "workspace" && loaded.has(snapshot.lang) && !loaded.has(lang)) {
    void hydrate(lang).then(() => {
      if (request === languageRequest && loaded.has(lang)) {
        applyDocumentLang(lang);
        setSnapshot(lang, true);
      }
    });
    return;
  }
  applyDocumentLang(lang);
  setSnapshot(lang, true);
  if (scope === "workspace") void hydrate(lang);
}

/**
 * Adopt the stored choice. Called once from the shell rather than on import, so
 * the module stays side-effect free and server rendering always starts from the
 * same default as the client's first paint.
 */
export function restoreStoredLanguage(nextScope: LocaleScope = "workspace") {
  // Migrates a legacy "myrehab_lang" value to uzcure.lang on this first read,
  // so an existing reader keeps the language they chose.
  const stored = readMigrated(STORAGE_KEY);
  const lang = isLanguageCode(stored) ? stored : accountLanguage ?? DEFAULT;
  ++languageRequest;
  requestedLanguage = lang;
  scope = nextScope;
  applyDocumentLang(lang);
  setSnapshot(lang, true);
  if (scope === "workspace") void hydrate(lang);
}

/** The account's preferred language (session-context `preferred_language`) opens the UI
 * until the reader picks one; a stored choice always wins. Never persisted: only the
 * reader's own choice (setLanguage) is written, so the account can change it later. */
export function adoptAccountLanguage(preferred: unknown): boolean {
  const lang = preferred === "uz-cyrl" ? "uz-Cyrl" : preferred;
  if (readMigrated(STORAGE_KEY) || !isLanguageCode(lang)) return false;
  accountLanguage = lang;
  applyLanguage(lang);
  return true;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const getSnapshot = () => snapshot;
/* The server has no stored preference, so it renders the default and the client
   adopts the stored choice on mount. Returning the live snapshot here instead
   would risk a hydration mismatch. */
const serverSnapshot: Snapshot = { lang: DEFAULT, messages: chromeMessages[DEFAULT] ?? {}, ready: false, corpusReady: false, failedLanguage: null };
const getServerSnapshot = (): Snapshot => serverSnapshot;

/* ------------------------------------------------------------------ hook --- */

export type Translate = (key: string, fallback?: string) => string;

/**
 * Substitute `{name}` placeholders in a translated string.
 *
 * Word order differs between the four languages, so a sentence cannot be built
 * by concatenating fragments — "{type} starts {when}" has to stay one corpus
 * entry the translator can reorder freely. Call sites were each chaining
 * `.replace('{total}', …)` by hand, which silently does nothing when a
 * translator writes the placeholder differently.
 *
 * An unmatched placeholder is left as written rather than blanked, so a corpus
 * typo shows up as visible `{typo}` text instead of a sentence with a hole in
 * it that nobody notices.
 */
export function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in values ? String(values[name]) : whole,
  );
}

/**
 * A server code through the corpus: `t(prefix + code)` when the corpus names
 * the code, otherwise one sentence in the reader's language that shows the raw
 * code. The call sites fell back to the code itself, often respelled as words
 * ("paused by admin"), which reads as untranslated copy in three of the four
 * languages (review-frontend §6).
 */
export function codeText(t: (key: string, fallback: string) => string, prefix: string, code: unknown): string {
  const raw = String(code ?? "").trim();
  const known = raw ? t(`${prefix}${raw}`, "") : "";
  return known || fill(t("codeUnrecognised", "Unrecognised value ({code})"), { code: raw || "—" });
}

/* Counted phrases (a number and the words it counts) are chosen by ONE
   mechanism, lib/i18n/counted.ts (root CG): `pluralCategory` and `pluralKey`
   lived here and served noun-only keys glued to a number by hand. */

export function useLanguage(): {
  lang: LanguageCode;
  t: Translate;
  ui: Translate;
  setLanguage: typeof setLanguage;
  ready: boolean;
  corpusReady: boolean;
  failedLanguage: LanguageCode | null;
  retryLanguage: () => void;
} {
  const global = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const scoped = useContext(ScopedLanguageContext);
  const current = scoped ?? global;

  const t = useCallback<Translate>(
    (key, fallback) => {
      // Product names win over every corpus, including the English fallback
      // path below, so no caller can reach a translated variant.
      const protectedTerm = PROTECTED_BRAND_TERMS[key];
      if (protectedTerm) return protectedTerm;
      const value = current.messages[key];
      if (typeof value === "string" && value !== "") return value;
      // A fallback for a non-English reader is recorded, never silent (audit 2026-10-17 B2-2).
      if (current.lang !== "en" && current.corpusReady) noteMissingTranslation(key, current.lang);
      const english = (loaded.get("en") ?? chromeMessages.en)?.[key];
      if (typeof english === "string" && english !== "") return english;
      return fallback ?? key;
    },
    [current],
  );

  /**
   * For chrome the React app words itself, where our English is authoritative
   * and the corpus supplies only the other three languages.
   *
   * The workspace says "Sign out securely", which is deliberately more explicit
   * than the corpus entry "Log out"; `t` would replace it, changing the English
   * UI and breaking the wording the auth contract tests assert. `ui` keeps our
   * English exactly and translates everywhere else.
   */
  const ui = useCallback<Translate>(
    (key, fallback) =>
      PROTECTED_BRAND_TERMS[key] ??
      (current.lang === "en" ? (fallback ?? key) : t(key, fallback)),
    [current, t],
  );

  return { lang: current.lang, t, ui, setLanguage, ready: current.ready, corpusReady: current.corpusReady, failedLanguage: current.failedLanguage, retryLanguage: () => setLanguage(requestedLanguage) };
}
