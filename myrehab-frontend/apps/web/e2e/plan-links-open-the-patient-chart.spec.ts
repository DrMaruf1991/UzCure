import { expect, test, type Page } from '@playwright/test';

/* A notification about a RehabPlan used to offer "Review" ->
   /dashboard/composer?plan_id=, which opened the readiness review. That review
   was removed with the clearance section (owner decision 2026-10-01) and the
   composer no longer reads plan_id, so the link landed on an empty composer.
   The row now opens the patient's chart, where the plan lives. Mocked by PATH
   (see doctor-inbox-pagination.spec.ts for why never by origin). */

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

async function mockInbox(page: Page) {
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json({ role: 'doctor', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/inbox/summary') return json({ alerts: 0, notifications: 1, total: 1, scope: { role: 'doctor', clinic_id: 1 } });
    if (path === '/inbox/unread-count') return json({ unread_count: 1, unresolved_alert_count: 0, by_severity: { normal: 1 } });
    if (path === '/inbox/' && request.method() === 'GET')
      return json({
        total: 1, unread_count: 1, unresolved_count: 0, page: 1, limit: 24, has_more: false,
        severity_totals: [{ severity: 'normal', total: 1, unread: 1 }],
        items: [{
          item_id: 'notification:9', source: 'notification', raw_id: 9,
          title: 'Patient resumed their plan', body: 'The patient resumed after 2 days.',
          type: 'patient_self_resumed', severity: 'normal', category: 'general',
          is_read: false, is_resolved: false, patient_id: 43,
          reference_type: 'rehab_plan', reference_id: 78, template_params: {},
        }],
      });
    if (path === '/plans/jobs') return json({ items: [], total: 0, limit: 24, has_next: false, next_cursor: null });
    return json({ detail: `Unhandled test endpoint: ${path}` }, 404);
  });
}

test('a notification about a plan opens its patient chart, never the empty composer', async ({ page }) => {
  await mockInbox(page);
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  const row = page.locator('[data-alert-item]', { hasText: 'Patient resumed their plan' }).first();
  await expect(row).toBeVisible();
  await expect(row.locator('a[href*="plan_id="]')).toHaveCount(0);
  await expect(row.locator('a[href="/dashboard/patient-chart?patient_id=43"]')).toHaveCount(1);
});
