import { expect, test } from '@playwright/test';
import { sessionContextBody, type SessionRole } from './support/session-context';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const dashboardCases = [
  { route: '/dashboard/today', role: 'doctor' },
  { route: '/dashboard/patients', role: 'doctor' },
  { route: '/dashboard/composer', role: 'doctor' },
  { route: '/dashboard/monitoring', role: 'doctor' },
  { route: '/dashboard/inbox', role: 'doctor' },
  { route: '/dashboard/mdt', role: 'doctor' },
  { route: '/dashboard/audit', role: 'doctor' },
  { route: '/dashboard/patient-chart', role: 'doctor' },
  { route: '/dashboard/settings', role: 'doctor' },
  { route: '/dashboard/news', role: 'doctor' },
  { route: '/dashboard/patient-today', role: 'patient' },
  { route: '/dashboard/patient-plan', role: 'patient' },
  { route: '/dashboard/patient-progress', role: 'patient' },
  { route: '/dashboard/patient-messages', role: 'patient' },
  { route: '/dashboard/patient-documents', role: 'patient' },
  { route: '/dashboard/patient-family', role: 'patient' },
  { route: '/dashboard/patient-settings', role: 'patient' },
  { route: '/dashboard/patient-teleconsult', role: 'patient' },
  { route: '/dashboard/patient-notifications', role: 'patient' },
  { route: '/dashboard/patient-mydisease', role: 'patient' },
  { route: '/dashboard/nurse', role: 'nurse' },
  { route: '/dashboard/nurse-today', role: 'nurse' },
  { route: '/dashboard/nurse-patients', role: 'nurse' },
  { route: '/dashboard/nurse-home-visits', role: 'nurse' },
  { route: '/dashboard/nurse-alerts', role: 'nurse' },
  { route: '/dashboard/nurse-documentation', role: 'nurse' },
  { route: '/dashboard/caregiver', role: 'caregiver' },
  { route: '/dashboard/caregiver-today', role: 'caregiver' },
  { route: '/dashboard/caregiver-plan', role: 'caregiver' },
  { route: '/dashboard/caregiver-reminders', role: 'caregiver' },
  { route: '/dashboard/caregiver-progress', role: 'caregiver' },
  { route: '/dashboard/caregiver-red-flags', role: 'caregiver' },
  { route: '/dashboard/clinic', role: 'clinic_admin' },
  { route: '/dashboard/clinic-dashboard', role: 'clinic_admin' },
  { route: '/dashboard/clinic-patients', role: 'clinic_admin' },
  { route: '/dashboard/clinic-doctors', role: 'clinic_admin' },
  { route: '/dashboard/clinic-requests', role: 'clinic_admin' },
  { route: '/dashboard/clinic-reports', role: 'clinic_admin' },
  { route: '/dashboard/admin', role: 'admin' },
  { route: '/dashboard/admin-dashboard', role: 'admin' },
  { route: '/dashboard/admin-users-mgmt', role: 'admin' },
  { route: '/dashboard/admin-doctors', role: 'admin' },
  { route: '/dashboard/admin-audit', role: 'admin' },
  { route: '/dashboard/admin-clinics-network', role: 'admin' },
  { route: '/dashboard/admin-clinic-admins', role: 'admin' },
  { route: '/dashboard/admin-analytics', role: 'admin' },
  { route: '/dashboard/gp-today', role: 'gp' },
  { route: '/dashboard/gp-population', role: 'gp' },
  { route: '/dashboard/gp-newly-enrolled', role: 'gp' },
  { route: '/dashboard/gp-patients', role: 'gp' },
  { route: '/dashboard/gp-returning-home', role: 'gp' },
  { route: '/dashboard/gp-follow-ups', role: 'gp' },
  { route: '/dashboard/gp-care-plans', role: 'gp' },
  { route: '/dashboard/gp-alerts', role: 'gp' }
] as const;

/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
async function mockWorkspaceShell(page: import('@playwright/test').Page, role: SessionRole) {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') {
      return json(sessionContextBody(role));
    }
    if (path === '/patient/education')
      return json({ total: 0, mandatory_count: 0, categories: [], entries: [] });
    if (path === '/caregivers/dashboard') return json({ patients: [] });
    if (path === '/admin/users/management')
      return json({
        summary: { total_users: 0, active_users: 0, invited_users: 0, suspended_users: 0 },
        users: [],
        pagination: { total: 0, page: 1, limit: 25, total_pages: 0 }
      });
    if (path === '/doctor-patient/my') return json([]);
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === '/mdt/dashboard')
      return json({
        today_meetings: [],
        pending_invitations: [],
        pending_access_requests: [],
        live_meetings: [],
        completed_recent: [],
        decisions_pending: 0,
        notification_status: 'scheduled',
        notification_note: 'All MDT meeting reminders are scheduled.'
      });
    if (path === '/mdt/patients/search')
      return json({ results: [{ patient_id: 153, label: 'Patient #153' }] });
    if (path === '/mdt/eligible-doctors')
      return json({ doctors: [{ user_id: 2, full_name: 'Dr Preview', specialty: 'cardiology', clinic_name: 'QA' }] });
    if (path === '/mdt/access-requests/approved') return json({ requests: [] });
    if (path.includes('/patients/') || path.includes('/patient/')) return json({});
    return json([]);
  });
}

test.describe('dashboard shell density', () => {
  for (const { route, role } of dashboardCases) {
    for (const size of [
      { name: 'office desktop', width: 1440, height: 900 },
      { name: 'large PC', width: 1920, height: 1080 },
      { name: 'laptop', width: 1366, height: 768 },
      { name: 'Chromebook', width: 1280, height: 720 }
    ] as const) {
      test(`${route} starts content without a dead top band on ${size.name}`, async ({ page }) => {
        await page.setViewportSize({ width: size.width, height: size.height });
        await mockWorkspaceShell(page, role);
        await page.goto(`${basePath}${route}`, { waitUntil: 'domcontentloaded' });
        await page.waitForTimeout(800);

        const metrics = await page.evaluate(() => {
        const box = (selector: string) => {
          const element = document.querySelector(selector);
          if (!element) return null;
          const rect = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          return {
            top: Math.round(rect.top),
            width: Math.round(rect.width),
            height: Math.round(rect.height),
            bottom: Math.round(rect.bottom),
            position: style.position
          };
        };
          const main = box('main');
          const topbar = box('[data-workspace-topbar]');
          const headerBottom = topbar?.bottom ?? 0;
          /* First visible content BELOW the header. The desktop compact route
             title deliberately shares the header row (uzcure-theme.css), so
             anything painted inside the header band is not "content below". */
          const first = Array.from(document.querySelectorAll('main *'))
            .map((element) => ({ rect: element.getBoundingClientRect(), style: getComputedStyle(element) }))
            .filter(({ rect, style }) => rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && rect.top >= headerBottom - 1)
            .map(({ rect }) => rect)
            .sort((x, y) => x.top - y.top)[0];
          return {
            topbar,
            main,
            measuredTopbarVar: getComputedStyle(document.documentElement).getPropertyValue('--uz-topbar-h').trim(),
            firstTop: Math.round(first?.top ?? 999),
            topGap: Math.round(first ? first.top - headerBottom : 999),
            overflowX: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1
          };
        });

        /* THE CONTRACT CHANGED, SO THE ORACLE CHANGED (OPUS-5, 2026-09-17).
           This spec was written for a floating header: position absolute and
           at most 300px wide. Commit 64251337 (merged at 95445d5d) made the
           session header a sticky, full-width row whose height is MEASURED and
           published as --uz-topbar-h, because the floating header overlapped
           the plan outline and focused controls. Every case failed on 3102 and
           on OPUS-5 candidates for that reason alone (evidence/opus-5/
           regression/density-today-*.txt), so the old assertions protected a
           design the product no longer has. What the spec is for is unchanged
           — no dead band above the work and no sideways scroll — and is now
           asserted against the current shell:
             - the header is sticky at the top, restrained (<= 64px), and its
               published height equals its rendered height;
             - main starts exactly where the header ends;
             - the first content below the header starts within main's own top
               padding (<= 24px), i.e. no dead band;
             - the document never scrolls sideways. */
        expect(metrics.topbar?.position, JSON.stringify(metrics)).toBe('sticky');
        expect(metrics.topbar?.top, JSON.stringify(metrics)).toBe(0);
        expect(metrics.topbar?.height, JSON.stringify(metrics)).toBeLessThanOrEqual(64);
        expect(parseFloat(metrics.measuredTopbarVar), JSON.stringify(metrics)).toBe(metrics.topbar?.height);
        expect(metrics.main?.top, JSON.stringify(metrics)).toBe(metrics.topbar?.bottom);
        expect(metrics.topGap, JSON.stringify(metrics)).toBeGreaterThanOrEqual(0);
        expect(metrics.topGap, JSON.stringify(metrics)).toBeLessThanOrEqual(24);
        expect(metrics.overflowX, JSON.stringify(metrics)).toBe(false);
      });
    }
  }

  test('MDT creation panel stays in document flow without overlapping the work queue', async ({
    page
  }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await mockWorkspaceShell(page, 'doctor');
    await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: 'domcontentloaded' });

    /* The create form now lives in a kit Drawer opened from the page
       header (MDT redesign 2026-09-28): it can no longer sit in, or push,
       the work queue's flow. The queue stays in the page beneath it. */
    const queue = page.getByText('Cross-patient work queue', { exact: true }).first();
    await expect(queue).toBeVisible();
    await expect(page.getByLabel('Clinical question', { exact: true })).toBeHidden();
    await page.getByRole('button', { name: 'Create case conference' }).first().click();
    const drawer = page.getByRole('dialog', { name: 'Create case conference' });
    await expect(drawer.getByLabel('Clinical question', { exact: true })).toBeVisible();
    await expect(queue).toBeAttached();
  });
});
