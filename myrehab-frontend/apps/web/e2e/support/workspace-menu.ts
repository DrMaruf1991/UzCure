/**
 * The workspace each seeded role signs in to, and the complete menu it must see.
 *
 * One table for both authorization suites (authenticated-role-read-matrix and
 * session-authorization-matrix): a refused screen must show the signed-in role's
 * OWN menu, complete and in order, and an authorised landing must show the same
 * list — comparing only the first item let a refused screen list another
 * workspace's links after it (external review of these oracles, M6).
 *
 * It is written out rather than imported from src/components/uz/nav.ts on
 * purpose: an oracle that reads the code under test cannot notice that code
 * changing. Landing routes are the sign-in destinations of the FINAL ledger's
 * Section 06; `session` is the role string the account's /auth/session-context
 * reports; `env` names its credentials (UZCURE_TEST_<env>_PHONE / _PASSWORD).
 */
export type RoleKey = 'doctor' | 'patient' | 'nurse' | 'caregiver' | 'clinic_admin' | 'admin' | 'gp';

export type WorkspaceMenu = { env: string; session: string; landing: string; sidebar: string[] };

export const WORKSPACE_MENUS: Record<RoleKey, WorkspaceMenu> = {
  doctor: {
    env: 'DOCTOR', session: 'doctor', landing: '/dashboard/today',
    // Grouped since the 2026-09 sidebar redesign: Main (today, patients,
    // inbox, monitoring) · Clinical work (composer, mdt, news) · Other.
    sidebar: ['today', 'patients', 'inbox', 'monitoring', 'composer', 'mdt', 'news', 'audit', 'settings'],
  },
  patient: {
    env: 'PATIENT', session: 'patient', landing: '/dashboard/patient-today',
    sidebar: ['patient-today', 'patient-plan', 'patient-progress', 'patient-mydisease', 'patient-messages', 'patient-teleconsult', 'patient-documents', 'patient-family', 'patient-notifications', 'patient-settings'],
  },
  nurse: {
    env: 'NURSE', session: 'nurse', landing: '/dashboard/nurse',
    sidebar: ['nurse', 'nurse-today', 'nurse-patients', 'nurse-home-visits', 'nurse-alerts', 'nurse-documentation', 'settings'],
  },
  caregiver: {
    env: 'CAREGIVER', session: 'caregiver', landing: '/dashboard/caregiver',
    sidebar: ['caregiver', 'caregiver-today', 'caregiver-plan', 'caregiver-reminders', 'caregiver-progress', 'caregiver-red-flags', 'settings'],
  },
  clinic_admin: {
    env: 'CLINIC_ADMIN', session: 'clinic_admin', landing: '/dashboard/clinic',
    sidebar: ['clinic', 'clinic-dashboard', 'clinic-patients', 'clinic-doctors', 'clinic-requests', 'clinic-reports', 'settings'],
  },
  admin: {
    env: 'SYSTEM_ADMIN', session: 'admin', landing: '/dashboard/admin',
    sidebar: ['admin', 'admin-dashboard', 'admin-clinics-network', 'admin-users-mgmt', 'admin-doctors', 'admin-clinic-admins', 'admin-analytics', 'admin-audit', 'settings'],
  },
  gp: {
    env: 'GP', session: 'gp', landing: '/dashboard/gp-today',
    sidebar: ['gp-today', 'gp-population', 'gp-patients', 'gp-alerts', 'settings'],
  },
};

export const ROLE_KEYS = Object.keys(WORKSPACE_MENUS) as RoleKey[];

/** The complete menu hrefs a signed-in role must see, in order. */
export const menuHrefs = (role: RoleKey): string[] => WORKSPACE_MENUS[role].sidebar.map((page) => `/dashboard/${page}`);

/** Credentials for a role, or null when the run was not given them. */
export function credentialsFor(role: RoleKey): { phone: string; password: string } | null {
  const prefix = `UZCURE_TEST_${WORKSPACE_MENUS[role].env}`;
  const phone = process.env[`${prefix}_PHONE`] ?? '';
  const password = process.env[`${prefix}_PASSWORD`] ?? '';
  return phone && password ? { phone, password } : null;
}

/** Roles whose credentials are missing. A barrier run with any of these is incomplete. */
export const rolesWithoutCredentials = (roles: readonly RoleKey[] = ROLE_KEYS): RoleKey[] => roles.filter((role) => !credentialsFor(role));
