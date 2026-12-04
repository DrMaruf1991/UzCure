import { createContext, useCallback, useContext, useMemo, type ReactNode } from "react";
import en from "./ui/en.json";
import ru from "./ui/ru.json";
import uz from "./ui/uz.json";
import uzCyrl from "./ui/uz-Cyrl.json";
import frontendCopy from "./frontend-copy.json";

export const UI_LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;
export type UiLocale = (typeof UI_LOCALES)[number];

export const UI_MESSAGES: Record<UiLocale, Record<string, string>> = {
  en,
  ru,
  uz,
  "uz-Cyrl": uzCyrl,
};

/** The product's own copy (findings, escalations, verdicts, fact groups), imported from myrehab-frontend. */
export const FRONTEND = frontendCopy as unknown as {
  source: { repository: string; commit: string };
  escalation: Record<string, [string, string]>;
  verdict: Record<string, [string, string]>;
  factCategory: Record<string, [string, string]>;
  otherFacts: [string, string];
  messages: Record<UiLocale, Record<string, string>>;
};

export function isUiLocale(value: string | null | undefined): value is UiLocale {
  return (UI_LOCALES as readonly string[]).includes(String(value));
}

export type Vars = Record<string, string | number>;
export type Translate = (key: string, vars?: Vars) => string;

function fill(text: string, vars?: Vars): string {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) => (name in vars ? String(vars[name]) : whole));
}

export function translator(locale: UiLocale): Translate {
  return (key, vars) => {
    const text = UI_MESSAGES[locale][key] ?? FRONTEND.messages[locale][key];
    // A missing key renders as itself (visible, never silently blank); tests require every key in all four.
    return fill(text ?? key, vars);
  };
}

interface I18n {
  locale: UiLocale;
  t: Translate;
  /** True when a key exists in the UI or the imported product copy. */
  has: (key: string) => boolean;
}

const I18nContext = createContext<I18n | null>(null);

export function I18nProvider({ locale, children }: { locale: UiLocale; children: ReactNode }) {
  const t = useMemo(() => translator(locale), [locale]);
  const has = useCallback((key: string) => key in UI_MESSAGES[locale] || key in FRONTEND.messages[locale], [locale]);
  const value = useMemo(() => ({ locale, t, has }), [locale, t, has]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18n {
  const value = useContext(I18nContext);
  if (!value) throw new Error("I18nProvider missing");
  return value;
}

/** HTML lang attribute for a UI locale. */
export function htmlLang(locale: UiLocale): string {
  return locale === "uz-Cyrl" ? "uz-Cyrl" : locale === "uz" ? "uz-Latn" : locale;
}
