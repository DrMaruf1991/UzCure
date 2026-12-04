export const previewDemoRoles = ['doctor', 'gp', 'clinic_admin', 'nurse', 'patient', 'caregiver', 'admin'] as const;
export type PreviewDemoRole = typeof previewDemoRoles[number];
export type PreviewDemoAccount = { role: PreviewDemoRole; phone: string; password: string };

/** Explicit public demonstration credentials for an isolated preview build only.
 * Never read private authentication or seed variables into a client bundle.
 */
export function previewDemoAccounts(apiBase: string, configured: string | undefined): PreviewDemoAccount[] {
  if (!configured) return [];
  try {
    const target = new URL(apiBase);
    if (target.origin !== 'https://preview.uzcure.com' &&
      !(['127.0.0.1', 'localhost'].includes(target.hostname) && ['http:', 'https:'].includes(target.protocol))) return [];
    const rows: unknown = JSON.parse(configured);
    if (!Array.isArray(rows) || rows.length !== previewDemoRoles.length) return [];
    const roles = new Set<string>(), phones = new Set<string>();
    for (const row of rows) {
      if (!row || typeof row !== 'object' || !previewDemoRoles.includes(row.role) ||
        typeof row.phone !== 'string' || !/^\+998\d{9}$/.test(row.phone) ||
        typeof row.password !== 'string' || row.password.length < 8 ||
        roles.has(row.role) || phones.has(row.phone)) return [];
      roles.add(row.role); phones.add(row.phone);
    }
    return previewDemoRoles.map(role => rows.find(row => row.role === role) as PreviewDemoAccount);
  } catch { return []; }
}

export const configuredPreviewDemoAccounts = previewDemoAccounts(
  process.env.NEXT_PUBLIC_API_BASE_URL ?? '/api',
  process.env.NEXT_PUBLIC_PREVIEW_DEMO_ACCOUNTS,
);
