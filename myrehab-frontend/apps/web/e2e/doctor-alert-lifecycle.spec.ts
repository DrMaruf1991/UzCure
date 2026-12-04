import { expect, test, type Page } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

type MockOptions = { failAction?: 'acknowledge' | 'resolve' };

async function mockDoctorInbox(page: Page, options: MockOptions = {}) {
/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
  const mutations: string[] = [];
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context')
      return json({ role: 'doctor', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/inbox/summary')
      return json({ alerts: 1, notifications: 0, total: 1, scope: { role: 'doctor', clinic_id: 1 } });
    if (path === '/inbox/unread-count')
      return json({ unread_count: 1, unresolved_alert_count: 1, by_severity: { critical: 1 } });
    if (path === '/inbox/' && request.method() === 'GET')
      return json({
        total: 1,
        unread_count: 1,
        unresolved_count: 1,
        // The feed states its own severity census; the strip is built from it
        // and never from the unread census (see inbox-severity-truth.spec.ts).
        severity_totals: [{ severity: 'critical', total: 1, unread: 1 }],
        items: [
          {
            item_id: 'alert:42',
            source: 'alert',
            raw_id: 42,
            title: 'Oxygen saturation decline',
            body: 'SpO₂ fell below the configured threshold.',
            type: 'vitals_threshold',
            severity: 'critical',
            category: 'clinical',
            is_read: false,
            is_resolved: false,
            patient_id: 17
          }
        ]
      });
    if (path === '/plans/jobs') return json({ items: [] });
    if (request.method() === 'PUT' && /^\/alerts\/42\/(acknowledge|resolve)$/.test(path)) {
      const action = path.endsWith('/resolve') ? 'resolve' : 'acknowledge';
      mutations.push(action);
      // Keep the mutation pending long enough to assert the real disabled and
      // aria-busy state, rather than only its settled result.
      await new Promise((resolve) => setTimeout(resolve, 800));
      if (options.failAction === action) return json({ detail: 'simulated failure' }, 503);
      return json({ status: action === 'resolve' ? 'resolved' : 'acknowledged', alert_id: 42 });
    }
    return json({ detail: `Unhandled test endpoint: ${path}` }, 404);
  });
  return mutations;
}

const locales = [
  { code: 'en', acknowledge: 'Acknowledge alert', resolve: 'Resolve alert' },
  { code: 'uz', acknowledge: 'Ogohlantirishni qabul qilish', resolve: 'Ogohlantirishni hal qilish' },
  { code: 'ru', acknowledge: 'Подтвердить оповещение', resolve: 'Закрыть оповещение' },
  { code: 'uz-Cyrl', acknowledge: 'Огоҳлантиришни қабул қилиш', resolve: 'Огоҳлантиришни ҳал қилиш' }
] as const;

for (const locale of locales) {
  test(`item-level clinical alert actions are localized in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), locale.code);
    await mockDoctorInbox(page);
    await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await expect(page.getByRole('button', { name: locale.acknowledge })).toBeVisible();
    await expect(page.getByRole('button', { name: locale.resolve })).toBeVisible();
  });
}

test('acknowledge and resolve mutate only the selected alert and reconcile counters', async ({ page }) => {
  const mutations = await mockDoctorInbox(page);
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });

  const card = page.getByRole('article').filter({ hasText: 'Oxygen saturation decline' });
  const acknowledge = card.getByRole('button', { name: 'Acknowledge alert' });
  await acknowledge.evaluate((element) => (element as HTMLButtonElement).click());
  await expect(card.getByRole('button', { name: 'Acknowledging…' })).toBeDisabled();
  await expect(card).toHaveAttribute('aria-busy', 'true');
  await expect(page.getByRole('status').filter({ hasText: 'Alert acknowledged.' })).toBeVisible();
  await expect(card.getByText('Read', { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Alert acknowledged.' })).toBeDisabled();
  expect(mutations).toEqual(['acknowledge']);

  const resolve = card.getByRole('button', { name: 'Resolve alert' });
  await resolve.evaluate((element) => (element as HTMLButtonElement).click());
  // consequential: the dialog names the alert and asks once (Part 7 final round)
  await page.getByRole('dialog', { name: 'Resolve this alert?' }).getByRole('button', { name: 'Resolve alert' }).click();
  await expect(card.getByRole('button', { name: 'Resolving…' })).toBeDisabled();
  await expect(page.getByRole('status').filter({ hasText: 'Alert resolved.' })).toBeVisible();
  await expect(card.getByText('Resolved', { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Alert resolved.' })).toBeDisabled();
  await expect(page.locator('[data-inbox-counter="unread"]')).toHaveText('0');
  await expect(page.locator('[data-inbox-counter="unresolved"]')).toHaveText('0');
  expect(mutations).toEqual(['acknowledge', 'resolve']);
});

test('a failed disposition remains retryable and exposes an accessible error', async ({ page }) => {
  const mutations = await mockDoctorInbox(page, { failAction: 'resolve' });
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });

  const card = page.getByRole('article').filter({ hasText: 'Oxygen saturation decline' });
  await card.getByRole('button', { name: 'Resolve alert' }).click();
  // consequential: the dialog names the alert and asks once (Part 7 final round)
  await page.getByRole('dialog', { name: 'Resolve this alert?' }).getByRole('button', { name: 'Resolve alert' }).click();
  await expect(card.getByRole('alert')).toHaveText('The alert was not changed. Try again.');
  // Defect 13: one vocabulary for the handling state. This used to assert
  // "Review required" — an obligation no /inbox/ field states — next to
  // "Resolved" and "Read", which are server facts. All three now come from
  // INBOX_HANDLING_VOCAB; the call to action lives on the card's own link.
  await expect(card.getByText('Unread', { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Resolve alert' })).toBeEnabled();
  expect(mutations).toEqual(['resolve']);
});
