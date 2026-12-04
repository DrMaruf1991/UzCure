'use client';

import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { apiHeaders, apiUrl, rememberClinicSlug, rememberCsrfToken } from '@/lib/api';
import { authUiCopy } from '@/lib/auth-ui-copy';
import { routeAfterSignIn } from '@/lib/doctor-specialty';
import { useLanguage } from '@/lib/i18n';
import { configuredPreviewDemoAccounts } from '@/lib/preview-demo-accounts';

const chipStyle = {
  padding: '7px 12px', borderRadius: '999px',
  background: 'hsl(var(--uz-on-brand) / .06)', border: '1px solid hsl(var(--uz-on-brand) / .12)',
  fontSize: '13px', lineHeight: '16px', color: 'hsl(var(--uz-on-brand) / .86)',
};

/** Administrator demonstration access is an explicit server capability. */
export function WorkspaceRoleAccess() {
  const router = useRouter();
  const { lang } = useLanguage();
  const copy = authUiCopy[lang];
  const inFlight = useRef(false);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [systemAdminEnabled, setSystemAdminEnabled] = useState(false);
  useEffect(() => {
    if (configuredPreviewDemoAccounts.length) return;
    const controller = new AbortController();
    void fetch(apiUrl('/public/client-config'), {
      credentials: 'include', signal: controller.signal,
    }).then(async response => {
      if (!response.ok) return;
      const config = await response.json() as { workspace_system_admin_access_enabled?: unknown };
      if (!controller.signal.aborted) {
        setSystemAdminEnabled(config.workspace_system_admin_access_enabled === true);
      }
    }).catch(() => { /* Unavailable configuration leaves administrator access disabled. */ });
    return () => controller.abort();
  }, []);
  // This preview uses seven ordinary password accounts. Its password-free
  // endpoint is disabled; do not advertise an unavailable parallel sign-in.
  if (configuredPreviewDemoAccounts.length) return null;
  const roles = [
    { key: 'doctor', label: copy.doctor }, { key: 'gp', label: copy.gp },
    { key: 'clinic_admin', label: copy.clinic }, { key: 'nurse', label: copy.nurse },
    { key: 'patient', label: copy.patient }, { key: 'caregiver', label: copy.caregiver },
  ];
  if (systemAdminEnabled) roles.push({ key: 'system_admin', label: copy.admin });

  async function openWorkspace(role: string) {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(role);
    setError('');
    try {
      const response = await fetch(apiUrl('/auth/workspace-access'), {
        method: 'POST', credentials: 'include',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ role }),
      });
      if (!response.ok) {
        setError(copy.exploreUnavailable);
        inFlight.current = false;
        setPending(null);
        return;
      }
      const payload = await response.json() as {
        role?: string | null; current_clinic_slug?: string | null;
        csrf_token?: string | null; workspace_read_only?: boolean | null;
      };
      rememberClinicSlug(payload.current_clinic_slug);
      rememberCsrfToken(payload.csrf_token);
      router.replace(await routeAfterSignIn(payload.role, payload.workspace_read_only === true));
      // Keep the guard until navigation unmounts us, including specialty reads.
    } catch {
      setError(copy.exploreFailed);
      inFlight.current = false;
      setPending(null);
    }
  }

  return <div style={{ marginTop: '24px' }}>
    <p style={{ margin: '0 0 12px', fontSize: '13px', lineHeight: '20px', color: 'hsl(var(--uz-on-brand) / .72)' }}>
      {copy.previewBody}
    </p>
    <div role="group" aria-label={systemAdminEnabled ? copy.enabledWorkspaces : copy.allWorkspaces} aria-busy={pending !== null} data-workspace-roles=""
      style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
      {roles.map(role => <button key={role.key} type="button" data-workspace-role={role.key}
        disabled={pending !== null} aria-busy={pending === role.key}
        onClick={() => void openWorkspace(role.key)}
        style={{ ...chipStyle, fontFamily: 'inherit', minHeight: '40px', cursor: pending ? 'wait' : 'pointer' }}>
        {role.label}
      </button>)}
      {!systemAdminEnabled ? <span style={{ ...chipStyle, display: 'inline-flex', alignItems: 'center' }}>{copy.admin}</span> : null}
    </div>
    {pending ? <p role="status" style={{ fontSize: '13px' }}>{copy.preparing}</p> : null}
    {error ? <p role="alert" style={{ fontSize: '13px' }}>{error}</p> : null}
  </div>;
}
