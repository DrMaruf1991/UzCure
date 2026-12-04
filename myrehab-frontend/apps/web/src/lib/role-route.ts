/**
 * The ONE place a backend session role string becomes a workspace.
 *
 * Before this, three resolvers disagreed (FINAL ledger F05/F06, NAV-106,
 * SEC-002): `routeForRole` looked the raw string up with `role in roleRoutes`,
 * so an inherited Object.prototype name ("constructor", "toString",
 * "__proto__") returned a function or object as the landing "route"; it was
 * also case-sensitive and knew no aliases, while `workspaceForSessionRole`
 * (nav.ts) and `matchesRole` (app-shell.tsx) lower-cased and accepted
 * "physician" / "family_doctor" / "system_admin". A "physician" session was
 * therefore authorised by the shell but sent nowhere by sign-in.
 *
 * The backend's User.role is one of the canonical names below (auth schema
 * Literal set; local `select role from users` recorded in OPUS-5 evidence).
 * The aliases are spellings the shell already accepted for the same
 * workspace; they are resolved here, once, and every caller uses this module.
 * Authorisation itself stays server-side — this only chooses which workspace
 * to show.
 */
export type WorkspaceRole = "doctor" | "patient" | "nurse" | "caregiver" | "clinic_admin" | "admin" | "gp";

const ROLE_TO_WORKSPACE: ReadonlyMap<string, WorkspaceRole> = new Map<string, WorkspaceRole>([
  ["doctor", "doctor"],
  ["physician", "doctor"],
  ["patient", "patient"],
  ["nurse", "nurse"],
  ["caregiver", "caregiver"],
  ["clinic_admin", "clinic_admin"],
  ["admin", "admin"],
  ["system_admin", "admin"],
  ["gp", "gp"],
  ["family_doctor", "gp"],
]);

/** Where each workspace lands after sign-in. */
export const WORKSPACE_LANDING: Readonly<Record<WorkspaceRole, string>> = Object.freeze({
  doctor: "/dashboard/today",
  patient: "/dashboard/patient-today",
  nurse: "/dashboard/nurse",
  gp: "/dashboard/gp-today",
  caregiver: "/dashboard/caregiver",
  clinic_admin: "/dashboard/clinic",
  admin: "/dashboard/admin",
});

/**
 * Resolve a backend session role to a workspace, or null for anything that is
 * not a known role. A Map lookup has no prototype chain, so no inherited name
 * can resolve; non-string input is rejected rather than coerced.
 */
export function workspaceForSessionRole(sessionRole: unknown): WorkspaceRole | null {
  if (typeof sessionRole !== "string") return null;
  return ROLE_TO_WORKSPACE.get(sessionRole.toLowerCase()) ?? null;
}

/** Landing route for a backend session role; null when the role is unknown. */
export function routeForRole(role: string | null | undefined): string | null {
  const workspace = workspaceForSessionRole(role);
  return workspace ? WORKSPACE_LANDING[workspace] : null;
}
