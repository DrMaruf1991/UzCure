/**
 * Medical specialties: one canonical key, one localized name, from the backend.
 *
 * WHY THIS IS NO LONGER A TABLE. This file carried 28 hand-written field names
 * ("Neurology", "Неврология"). The backend vocabulary grew to 55 keys and serves
 * practitioner titles in all four languages from GET /api/eb-feed/specialties
 * (backend bf9f9cb0; USER-ADDENDUM 2026-09-17 ADD-SPEC-001/006/008). Two tables
 * meant two names for one key across screens — exactly what ADD-SPEC-001
 * forbids — and every key added after the table was written rendered de-snaked
 * English. The vocabulary is now read once per page load and shared.
 *
 * WHAT A SCREEN SEES.
 *   - while the vocabulary loads: `null` — the caller's own "not shown yet"
 *     rendering, never a provisional second name that changes a moment later;
 *   - a key the vocabulary names: that name, in the reader's language;
 *   - a key it does not name, or a vocabulary that could not be read: the key
 *     de-snaked, so a recorded specialty is never hidden as if absent;
 *   - an absent value or a placeholder ("unspecified"): `null`.
 *
 * HOW A SCREEN USES IT. Only through useSpecialtyNames(): the hook subscribes
 * the component and binds the reader's language, so a name that arrives after
 * the first render always re-renders. A plain label function was exported
 * before, and the patient care team called it without subscribing — nothing
 * started the request and no specialty ever appeared, in any language
 * (e2e/specialty-label-source.spec.ts, 4/4 failing at da20cd33). The plain
 * functions are private now, so that defect is a type error.
 * scripts/check-specialty-label-source.mjs fails for any other label table.
 *
 * GET /eb-feed/specialties is public (answers 200 without a session, local
 * API 2026-09-17), so every role reads the same names.
 */
import { useEffect, useSyncExternalStore } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";

type Labels = Partial<Record<LanguageCode, string>>;
export type SpecialtyVocabulary =
  | { status: "loading" }
  | { status: "failed" }
  | { status: "ready"; keys: readonly string[]; labels: Readonly<Record<string, Labels>> };

let vocabulary: SpecialtyVocabulary = { status: "loading" };
let request: Promise<void> | null = null;
const listeners = new Set<() => void>();

function publish(next: SpecialtyVocabulary) {
  vocabulary = next;
  listeners.forEach((listener) => listener());
}

/** Read the vocabulary once; concurrent callers share the one request. */
export function loadSpecialtyVocabulary(): Promise<void> {
  if (request) return request;
  request = (async () => {
    try {
      const response = await apiFetch("/eb-feed/specialties");
      if (!response.ok) throw new Error(String(response.status));
      const payload = (await response.json()) as { specialties?: unknown; labels?: unknown };
      const keys = Array.isArray(payload.specialties) ? payload.specialties.filter((key): key is string => typeof key === "string") : [];
      const labels = payload.labels && typeof payload.labels === "object" ? (payload.labels as Record<string, Labels>) : {};
      if (!keys.length) throw new Error("empty vocabulary");
      publish({ status: "ready", keys, labels });
    } catch {
      publish({ status: "failed" });
      request = null; // a later page may retry
    }
  })();
  return request;
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};
const snapshot = () => vocabulary;
const loadingSnapshot: SpecialtyVocabulary = { status: "loading" };
const serverSnapshot = () => loadingSnapshot;

/** Subscribes the calling component, so labels appear when the vocabulary lands. */
function useSpecialtyVocabulary(): SpecialtyVocabulary {
  const current = useSyncExternalStore(subscribe, snapshot, serverSnapshot);
  useEffect(() => {
    if (vocabulary.status !== "ready") void loadSpecialtyVocabulary();
  }, []);
  return current;
}

/** Values that mean "no specialty recorded" rather than naming one.
 *  "general" and "unknown" are the backend's own no-specialty sentinels
 *  (app/services/doctor_specialty.py `canonicalize_specialty` rejects "",
 *  "general", "unspecified" and "unknown"); without them a doctor stored as
 *  "general" printed "General" as if it were a declared specialty. */
const ABSENT = new Set(["unspecified", "not_specified", "not specified", "none", "null", "general", "unknown"]);

/** The canonical keys, once loaded; empty before that. */
function specialtyKeys(): readonly string[] {
  return vocabulary.status === "ready" ? vocabulary.keys : [];
}

/** A specialty key rendered in `lang` (see the file header for the four cases). */
function specialtyLabel(value: unknown, lang: LanguageCode): string | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const key = value.trim();
  if (ABSENT.has(key.toLowerCase())) return null;
  if (vocabulary.status === "loading") return null;
  if (vocabulary.status === "ready") {
    const named = vocabulary.labels[key];
    /* Uzbek Cyrillic falls back to the Uzbek (Latin) title — same language,
       other script — before English. Never transliterated here (LANG-006). */
    const label = named?.[lang] || (lang === "uz-Cyrl" ? named?.uz : undefined) || named?.en;
    if (label) return label;
  }
  const words = key.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export type SpecialtyNames = {
  /** "loading" until the shared read settles; "failed" keeps de-snaked keys. */
  status: SpecialtyVocabulary["status"];
  /** Canonical keys, in the vocabulary's order (empty until loaded). */
  keys: readonly string[];
  /** The practitioner title for a stored key in the reader's language, or null. */
  label: (value: unknown) => string | null;
  /** Search rule for pickers: the reader's title, the English title, the key, or
   *  the key with spaces contains the query (case-insensitive). */
  matches: (key: string, query: string) => boolean;
};

/**
 * The ONE way a component names specialties. Subscribes the component to the
 * shared vocabulary (one request per page) and binds the reader's language.
 */
export function useSpecialtyNames(): SpecialtyNames {
  const current = useSpecialtyVocabulary();
  const { lang } = useLanguage();
  return {
    status: current.status,
    keys: current.status === "ready" ? current.keys : specialtyKeys(),
    label: (value: unknown) => specialtyLabel(value, lang),
    matches: (key: string, query: string) => {
      const needle = query.trim().toLocaleLowerCase();
      if (!needle) return true;
      const english = current.status === "ready" ? current.labels[key]?.en ?? "" : "";
      return [specialtyLabel(key, lang) ?? "", english, key, key.replaceAll("_", " ")].some((text) => text.toLocaleLowerCase().includes(needle));
    },
  };
}
