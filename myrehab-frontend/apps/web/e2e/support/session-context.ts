/**
 * THE /auth/session-context BODY, AS THE SERVER SENDS IT, IN ONE PLACE.
 *
 * Specs each wrote their own copy of this payload, so each copy described the
 * API of the day it was written. The server has since added
 * `specialty_required` (backend auth.py session_context, ADD-SPEC-009): it is
 * always present. A copy without it made DoctorSpecialtyGate fall back to the
 * profession read and hold every doctor route on the specialty step, so the
 * spec measured the step instead of the workspace (dashboard-shell-density,
 * 2026-09-30). Specs build the body here and override only what they test.
 */
import type { WorkspaceRole } from "../../src/lib/role-route";

/* The product's own role type: the fixture cannot name a role the app does not have. */
export type SessionRole = WorkspaceRole;

export function sessionContextBody(role: SessionRole, overrides: Record<string, unknown> = {}) {
  return {
    role,
    user_id: 1,
    display_name: "Dr Preview",
    current_clinic_slug: "qa",
    workspace_read_only: false,
    workspace_session: true,
    // A doctor with a confirmed specialty; a spec about the hold overrides it.
    specialty_required: false,
    ...overrides,
  };
}
