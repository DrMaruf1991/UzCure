"use client";

import type { ReactNode } from "react";

import { useLanguage } from "@/lib/i18n";
import { Button } from "./primitives";
import { LoadingState } from "./states";

/**
 * A workspace route's content waits for the first complete corpus, so nothing
 * is painted in the English fallback under the chosen language (A-FE-4). Only
 * the chrome, bundled in all four languages, shows meanwhile. A failed corpus
 * says so and offers the retry; the case and the generation are server state
 * and are not touched.
 *
 * A switch whose corpus fails keeps the current language on screen, so the
 * alert then sits above the content instead of replacing it. The children keep
 * their slot either way, so the alert never remounts them.
 */
export function LocaleBoundary({ children }: { children: ReactNode }) {
  const { corpusReady, failedLanguage, retryLanguage, t } = useLanguage();
  const recovery = failedLanguage ? (
    <div className="uz-surface mb-section p-panel" data-locale-recovery role="alert">
      <p>{t("rehabLocaleLoadError", "The selected interface language could not load. Your saved case and generation are unchanged.")}</p>
      <Button className="mt-3" onClick={retryLanguage}>{t("shared.empty.retry", "Try again")}</Button>
    </div>
  ) : null;
  if (corpusReady) return <>{recovery}{children}</>;
  return recovery ?? <LoadingState />;
}
