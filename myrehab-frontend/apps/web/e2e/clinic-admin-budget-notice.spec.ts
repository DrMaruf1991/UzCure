/* RC-5 (v2 engine 1b4c74d): when a clinic's 24-hour plan-generation spend
 * reaches its daily budget, the engine stages one in-app notice per clinic
 * administrator, type and template `generation_daily_budget_reached`, params
 * { clinic_id, budget_usd } (app/services/generation_notifications.py
 * queue_daily_budget_notice; router target "doctor" = the addressed user,
 * surface ("system", REVIEW), so it is read through GET /inbox/).
 *
 * The clinic administrator's bell read only /clinic/join-requests, so the
 * notice reached no screen the administrator has. It now also reads the head of
 * /inbox/, and this type is worded from the locale files with the server's
 * budget figure, in all four languages, whatever text the server rendered.
 * Every backend call is mocked at the network edge. */
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { fill } from '../src/lib/i18n';
import { shellCopy } from '../src/lib/shell-copy';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const bundle = (lang: string): Record<string, string> =>
  JSON.parse(readFileSync(path.join(__dirname, '..', 'src/locales', `${lang}.json`), 'utf-8'));

async function clinicAdmin(page: Page, lang: string) {
  await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { authenticated: true, role: 'clinic_admin', full_name: 'Clinic Admin', current_clinic_slug: 'main', workspace_session: true } }),
  );
  await page.route('**/api/eb-feed/specialties', (route) => route.fulfill({ json: { specialties: [], labels: {} } }));
  await page.route('**/api/clinic/join-requests**', (route) => route.fulfill({ json: { requests: [], total: 0 } }));
  await page.route('**/api/inbox/?**', (route) =>
    route.fulfill({
      json: {
        total: 1,
        unread_count: 1,
        unresolved_count: 0,
        page: 1,
        limit: 6,
        has_more: false,
        severity_totals: [],
        items: [
          {
            item_id: 'notification:91',
            source: 'notification',
            raw_id: 91,
            // A backend without the template falls back to the stored type: the
            // screen must not depend on the server's rendering of this notice.
            title: 'generation_daily_budget_reached',
            body: '',
            type: 'generation_daily_budget_reached',
            severity: 'high',
            category: 'general',
            is_read: false,
            is_resolved: false,
            created_at: '2026-10-05T09:00:00Z',
            template_key: 'generation_daily_budget_reached',
            template_params: { clinic_id: 3, budget_usd: '150.00' },
          },
        ],
      },
    }),
  );
}

for (const lang of LANGS) {
  test(`the clinic administrator's bell states the daily generation budget notice (${lang})`, async ({ page }) => {
    const words = bundle(lang);
    const title = words['notif.generationDailyBudgetReached.title'];
    const body = words['notif.generationDailyBudgetReached.body'];
    expect(title, `${lang} title`).toBeTruthy();
    expect(body, `${lang} body`).toContain('{budget_usd}');
    if (lang !== 'en') expect(title).not.toBe(bundle('en')['notif.generationDailyBudgetReached.title']);
    await clinicAdmin(page, lang);
    await page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: 'domcontentloaded' });
    const bell = page.getByTestId('shell-notifications');
    await expect(bell).toBeVisible({ timeout: 30_000 });
    await bell.click();
    // Base UI labels the popup by its trigger (aria-labelledby), whose name the shell builds as
    // "<Notifications>: <n unread>" (notifications-menu.tsx BellPopover); the one row is unread.
    const copy = shellCopy[lang];
    const menu = page.getByRole('menu', { name: `${copy.notifications}: ${fill(copy.unread, { n: 1 })}`, exact: true });
    await expect(menu).toContainText(title, { timeout: 15_000 });
    await expect(menu).toContainText(body.replace('{budget_usd}', '150.00'));
    await expect(menu).not.toContainText('generation_daily_budget_reached');
  });
}
