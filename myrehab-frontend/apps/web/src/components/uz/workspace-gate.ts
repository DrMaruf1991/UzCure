/**
 * The ONE place a panel turns the shared workspace session into a gate state.
 *
 * THE DEFECT THIS CLOSES — an authorisation statement the server never made.
 *
 * Every doctor panel decided its own access from `session.role` alone:
 *
 *     if (session.role !== "doctor") return setState("forbidden");
 *
 * `useSession()` publishes FOUR states (`loading`, `signed-out`, `ready`,
 * `error`) and sets `role` to `null` in three of them. The line above collapses
 * all three into one answer, and the answer it gives is a claim about the
 * reader's role:
 *
 *   - while /auth/session-context is still in flight, the doctor is told
 *     "your current role cannot open this" and then the panel silently
 *     replaces it with content once the role arrives — measured as a visible
 *     false denial on every cold load of /dashboard/mdt, /dashboard/audit,
 *     /dashboard/settings and /dashboard/patient-chart;
 *   - when the session request FAILS, the screen still says "your role cannot
 *     open this". The server said nothing about the role. That is mandate §2:
 *     the screen may never state something the server did not say;
 *   - when the session is signed out, the same role sentence appears although
 *     these components already carry a `SignedOutState` that says the true
 *     thing.
 *
 * And it re-implemented role resolution with a literal, next to the merged
 * resolver (`lib/role-route.ts`, 86855b1f) whose whole purpose is that the
 * shell and the panels cannot disagree about what a session role means: the
 * shell admits "physician" to the doctor workspace, the literal refuses it, so
 * the rail shows a screen its own panel then calls forbidden.
 *
 * `workspaceGateState` answers with the state the SESSION is in, and only
 * reaches a role verdict once there is a resolved session to have a verdict
 * about. It is the same shape the clinic and admin gates already converged on
 * (`session.status === "signed-out"` / `!== "ready"` before the role branch);
 * this makes it one function instead of a pattern people copy correctly some
 * of the time.
 */
import { workspaceForSessionRole, type WorkspaceRole } from "@/lib/role-route";
import type { SessionContextValue } from "@/components/uz/session";

/** The states every gated panel in this workspace already renders. */
export type WorkspaceGateState = "loading" | "signed-out" | "forbidden" | "error" | "ready";

/**
 * Resolve the shared workspace session into a gate state for `workspace`.
 *
 * `ready` is returned only when the session resolved AND the shared resolver
 * maps its role to this workspace. Nothing here authorises anything: the
 * server remains the authority and every protected response is still read for
 * 401/403. This decides what the screen is allowed to SAY while it waits.
 */
export function workspaceGateState(
  session: Pick<SessionContextValue, "status" | "role">,
  workspace: WorkspaceRole,
): WorkspaceGateState {
  if (session.status === "loading") return "loading";
  if (session.status === "signed-out") return "signed-out";
  if (session.status === "error") return "error";
  return workspaceForSessionRole(session.role) === workspace ? "ready" : "forbidden";
}
