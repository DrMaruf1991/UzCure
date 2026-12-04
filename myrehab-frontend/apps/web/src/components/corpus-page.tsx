"use client";

import { useEffect, type ReactNode } from "react";

import { LocaleBoundary } from "@/components/uz/locale-boundary";
import { loadLanguageMessages, useLanguage } from "@/lib/i18n";

/**
 * A page outside /dashboard whose words are locale keys.
 *
 * LocaleBootstrap hydrates the full corpus only inside the workspace; a public
 * route reads the bundled chrome, which does not carry these keys, so a bare
 * `t(key)` there painted the raw key (measured: the /doctor-preview pages after
 * FE-8 moved their literals into the locale files). Each call carries its
 * English fallback, so English paints at once, prerendered, and is interactive
 * from the first frame (the skip link is the first Tab stop). Another language
 * loads its corpus and the page waits in the shared LocaleBoundary until it is
 * in, so nothing is painted in English under that language.
 */
export function CorpusPage({ children }: { children: ReactNode }) {
  const { lang } = useLanguage();
  useEffect(() => {
    void loadLanguageMessages(lang).catch(() => undefined);
  }, [lang]);
  if (lang === "en") return <>{children}</>;
  return <LocaleBoundary>{children}</LocaleBoundary>;
}
