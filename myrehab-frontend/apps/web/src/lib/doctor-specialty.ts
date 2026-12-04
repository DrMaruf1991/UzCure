/**
 * The doctor's recorded specialty, and the one place that decides whether a
 * doctor must choose it before entering the workspace (ADD-SPEC-005).
 *
 * Contract (backend app/api/endpoints/eb_feed.py):
 *   GET /eb-feed/profession   { specialty: key | null, subspecialties, status, version, … }
 *                             `specialty` is null for the "unspecified" placeholder
 *                             (public_specialty, backend 3f5792e5).
 *   GET /eb-feed/specialties  titles, read only through useSpecialtyNames() (lib/specialties.ts)
 *   PUT /eb-feed/profession   { specialty: key, subspecialties?: string[] }
 *                             → { status: "saved" | "specialty_change_requires_review", … }
 *
 * The step is required only when the server has no specialty for this doctor.
 * A doctor with any recorded specialty (verified, pending or under review)
 * never sees it. The web app does not decide the specialty's validity. The
 * server canonicalises and validates it.
 */
import { apiFetch } from "@/lib/api";
import { routeForRole } from "@/lib/role-route";

export const SPECIALTY_STEP_ROUTE = "/specialty";

export type DoctorProfession = {
  specialty: string | null;
  subspecialties?: string[] | null;
  status?: string | null;
  version?: number | null;
};



/** null when the profession could not be read: callers must not trap a doctor out of clinical work on a failed read. */
export async function readDoctorProfession(signal?: AbortSignal): Promise<DoctorProfession | null> {
  try {
    const response = await apiFetch("/eb-feed/profession", { signal });
    if (!response.ok) return null;
    return (await response.json()) as DoctorProfession;
  } catch {
    return null;
  }
}

export function needsSpecialtyStep(profession: DoctorProfession | null): boolean {
  return profession !== null && !profession.specialty;
}

/**
 * Whether the server holds this session for a specialty choice.
 *
 * The authority is `GET /auth/session-context` → `specialty_required`
 * (ADD-SPEC-009, backend ecdcd984), which is false for read-only demo sessions.
 * An API from before that field existed is answered from the profession
 * (`specialty: null` → required). A failed read answers false: the server's own
 * 428 SPECIALTY_REQUIRED still routes the doctor to the step on the next
 * request (lib/api.ts), so nothing is skipped by it.
 */
export async function readSpecialtyRequired(signal?: AbortSignal): Promise<boolean> {
  try {
    const response = await apiFetch("/auth/session-context", { signal });
    if (!response.ok) return false;
    const session = (await response.json()) as { role?: string | null; specialty_required?: boolean | null; workspace_read_only?: boolean | null };
    if (typeof session.specialty_required === "boolean") return session.specialty_required;
    if (session.role !== "doctor" || session.workspace_read_only === true) return false;
    return needsSpecialtyStep(await readDoctorProfession(signal));
  } catch {
    return false;
  }
}

/** Only an in-app workspace path may be a return target, never an absolute or external URL. */
export function safeReturnPath(value: string | null | undefined): string | null {
  if (!value || !value.startsWith("/dashboard/") || value.startsWith("//") || value.includes("\\")) return null;
  return value;
}

export function specialtyStepHref(returnTo: string | null): string {
  const safe = safeReturnPath(returnTo);
  return safe ? `${SPECIALTY_STEP_ROUTE}?next=${encodeURIComponent(safe)}` : SPECIALTY_STEP_ROUTE;
}

/**
 * Where a freshly signed-in user goes. A doctor with no recorded specialty goes
 * to the selection step first. Everyone else goes to their role's workspace.
 */
export async function routeAfterSignIn(role: string | null | undefined, readOnly = false): Promise<string> {
  const roleRoute = routeForRole(role) ?? "/dashboard";
  if (role !== "doctor" || readOnly) return roleRoute;
  return (await readSpecialtyRequired()) ? specialtyStepHref(roleRoute) : roleRoute;
}
