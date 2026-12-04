/**
 * Canonical route manifest for the React workspace — which pages each role may
 * reach.
 *
 * This is a PORT, not a mirror. The legacy HTML app carried the original at
 * src/js/app/route-manifest.js and CI read it from there, which meant deleting
 * the HTML app would have taken the route-semantics gate down with it. The React
 * app owns its own copy now, so it stands alone once the HTML is retired.
 *
 * While the legacy app still exists, scripts/check-route-manifest-parity.mjs
 * asserts the two are identical, so this copy is proven equal rather than
 * assumed equal. That check disables itself automatically when the legacy file
 * is gone.
 */
/* The four role LANDING routes are listed first in each role's array.
   role-route.ts sends nurses to /dashboard/nurse, caregivers to
   /dashboard/caregiver, clinic admins to /dashboard/clinic and both admin and
   system_admin to /dashboard/admin. All four pages exist, render, and answer
   200 in production — but none of them appeared here, so five of the eight
   role->route mappings pointed at a page this manifest did not list. The
   consequence is not cosmetic: check-route-semantics.mjs validates only what
   this file lists, so the FIRST page four of the seven workspace roles ever see
   was excluded from route-semantics validation.
   Note: `system_admin` is still not a key here. It shares /dashboard/admin with
   `admin`, so the PAGE is now validated; giving the role its own identical
   array would duplicate the list rather than cover anything new. */
export const routeManifest = {
  doctor: ["today", "patients", "composer", "inbox", "mdt", "audit", "patient-chart", "monitoring", "settings", "news", "video-review"],
  patient: [
    "patient-today",
    "patient-plan",
    "patient-progress",
    "patient-messages",
    "patient-documents",
    "patient-family",
    "patient-settings",
    "patient-teleconsult",
    "patient-notifications",
    "patient-mydisease",
  ],
  nurse: ["nurse", "nurse-today", "nurse-patients", "nurse-home-visits", "nurse-alerts", "nurse-documentation", "settings"],
  caregiver: ["caregiver", "caregiver-today", "caregiver-plan", "caregiver-reminders", "caregiver-progress", "caregiver-red-flags", "settings"],
  admin: [
    "admin",
    "admin-dashboard",
    "admin-users-mgmt",
    "admin-doctors",
    "admin-audit",
    "admin-clinics-network",
    "admin-clinic-admins",
    "admin-analytics",
    "settings",
  ],
  clinic_admin: ["clinic", "clinic-dashboard", "clinic-patients", "clinic-doctors", "clinic-requests", "clinic-reports", "settings"],
  /* Family doctor. A seventh workspace, not a variant of `doctor`: a specialist
     reaches patients through a clinical assignment, a GP through territorial
     responsibility for the community they serve. The page set mirrors that —
     a population rather than a caseload, and handover rather than referral
     alone. */
  // Six further GP screens (medications, rehabilitation, referrals,
  // messages, population-health, reports) were removed: each declared a
  // /api/territory/* contract that returns 404 in production, so they could
  // only ever render "unavailable". The requirement these screens sit under is
  // territorial continuity, which the eight below fully serve.
  gp: [
    "gp-today",
    "gp-population",
    "gp-newly-enrolled",
    "gp-patients",
    "gp-returning-home",
    "gp-follow-ups",
    "gp-care-plans",
    "gp-alerts",
    "settings",
  ],
} as const satisfies Record<string, readonly string[]>;

export type ManifestRole = keyof typeof routeManifest;

/** Every dashboard route the workspace must serve, deduplicated and sorted. */
export function manifestRoutes(): string[] {
  const pages = Object.values(routeManifest).flat() as string[];
  return [...new Set(pages)].map((page) => `/dashboard/${page}`).sort();
}
