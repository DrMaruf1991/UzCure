"use client";

import { useLanguage } from "@/lib/i18n";

/**
 * The /dashboard route heading's words, translated.
 *
 * app/dashboard/page.tsx is a server component, so it cannot call useLanguage().
 * Its heading was therefore three hardcoded English strings -- "Secure workspace
 * boundary", "Clinical workspace access", "Your role determines which protected
 * dashboard can open." -- rendered identically to every reader, on the page every
 * signed-in user passes through before their workspace opens.
 *
 * The h1 itself is the Doorway frame's (`id="dashboard-title"`, which the page's
 * section is labelled by); these are only the strings it holds, so the route
 * keeps exactly one h1 source (scripts/check-route-semantics.mjs).
 */
export function DashboardRouteEyebrow() {
  const { t } = useLanguage();
  return <>{t("dashPageEyebrow", "Secure workspace")}</>;
}

export function DashboardRouteTitle() {
  const { t } = useLanguage();
  return <>{t("dashPageTitle", "Clinical workspace access")}</>;
}

export function DashboardRouteBody() {
  const { t } = useLanguage();
  return <>{t("dashPageBody", "Your role determines which protected workspace can open.")}</>;
}
