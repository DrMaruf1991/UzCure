import { expect, test } from '@playwright/test';
import { sessionContextBody, type SessionRole } from './support/session-context';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const cases = [
  { route: '/dashboard/today', role: 'doctor' },
  { route: '/dashboard/composer', role: 'doctor' },
  { route: '/dashboard/patient-today', role: 'patient' },
  { route: '/dashboard/nurse-today', role: 'nurse' },
  { route: '/dashboard/caregiver-today', role: 'caregiver' },
  { route: '/dashboard/clinic-dashboard', role: 'clinic_admin' },
  { route: '/dashboard/admin-users-mgmt', role: 'admin' },
  { route: '/dashboard/gp-today', role: 'gp' }
] as const;

const viewports = [
  { name: 'office desktop', width: 1440, height: 900 },
  { name: 'laptop', width: 1366, height: 768 },
  { name: 'Chromebook', width: 1280, height: 720 },
  { name: 'tablet', width: 834, height: 1194 }
] as const;

const languages = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
async function mockWorkspace(page: import('@playwright/test').Page, role: SessionRole) {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context')
      return json(sessionContextBody(role));
    if (path === '/doctor-patient/my') return json([]);
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === '/caregivers/dashboard') return json({ patients: [] });
    if (path === '/patient/education') return json({ total: 0, mandatory_count: 0, categories: [], entries: [] });
    if (path === '/admin/users/management')
      return json({
        summary: { total_users: 0, active_users: 0, invited_users: 0, suspended_users: 0 },
        users: [],
        pagination: { total: 0, page: 1, limit: 25, total_pages: 0 }
      });
    return json([]);
  });
}

test.describe('representative dashboard visual structure', () => {
  for (const { route, role } of cases) {
    for (const lang of languages) {
      for (const viewport of viewports) {
        test(`${route} holds structure in ${lang} on ${viewport.name}`, async ({ page }, testInfo) => {
          await page.setViewportSize({ width: viewport.width, height: viewport.height });
          await mockWorkspace(page, role);
          await page.addInitScript((value) => {
            localStorage.setItem('uzcure.lang', value);
            localStorage.setItem('myrehab_lang', value);
          }, lang);
          await page.goto(`${basePath}${route}`, { waitUntil: 'domcontentloaded' });
          await page.waitForTimeout(1000);

          await expect(page.locator('[data-app-shell]')).toBeVisible();
          await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

          const metrics = await page.evaluate(() => {
            const rect = (selector: string) => {
              const element = document.querySelector(selector);
              if (!element) return null;
              const box = element.getBoundingClientRect();
              const style = getComputedStyle(element);
              return {
                left: Math.round(box.left),
                top: Math.round(box.top),
                width: Math.round(box.width),
                height: Math.round(box.height),
                right: Math.round(box.right),
                bottom: Math.round(box.bottom),
                position: style.position
              };
            };
            const topbar = rect('.uz-workspace-topbar');
            const sidebar = rect('aside');
            const main = rect('main');
            const h1 = rect('h1');
            const first = Array.from(document.querySelectorAll('main *'))
              .map((element) => {
                const box = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return { box, style };
              })
              .filter(({ box, style }) => box.width > 0 && box.height > 0 && style.display !== 'none' && style.visibility !== 'hidden')
              .map(({ box }) => box)
              .sort((a, b) => a.top - b.top)[0];
            const clippedVisible = Array.from(document.querySelectorAll('a, button, input, select, textarea, [role="button"]')).filter((element) => element.closest('main'))
              .flatMap((element, index) => {
                const box = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                if (style.display === 'none' || style.visibility === 'hidden' || box.width === 0 || box.height === 0) return [];
                if (box.left < -1 || box.right > window.innerWidth + 1) return [`${index}:${element.tagName}:${Math.round(box.left)}-${Math.round(box.right)}`];
                return [];
              });
            return {
              viewport: { width: innerWidth, height: innerHeight },
              scrollWidth: document.documentElement.scrollWidth,
              clientWidth: document.documentElement.clientWidth,
              topbar,
              sidebar,
              main,
              h1,
              firstTop: Math.round(first?.top ?? 999),
              topGap: Math.round(first && main ? first.top - main.top : 999),
              clippedVisible
            };
          });

          expect(metrics.scrollWidth, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.clientWidth + 1);
          expect(metrics.clippedVisible, JSON.stringify(metrics)).toEqual([]);
          expect(metrics.h1?.bottom, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.viewport.height * 0.45);
          if (viewport.width >= 1024) {
            expect(metrics.topbar?.position, JSON.stringify(metrics)).toBe('absolute');
            expect(metrics.topbar?.width, JSON.stringify(metrics)).toBeLessThanOrEqual(300);
            expect(metrics.topGap, JSON.stringify(metrics)).toBeLessThanOrEqual(6);
            expect(metrics.sidebar?.width, JSON.stringify(metrics)).toBeGreaterThanOrEqual(240);
            expect(metrics.main?.left, JSON.stringify(metrics)).toBeGreaterThanOrEqual((metrics.sidebar?.right ?? 0) - 1);
          } else {
            expect(metrics.topbar?.height, JSON.stringify(metrics)).toBeLessThanOrEqual(72);
            expect(metrics.sidebar?.width ?? 0, JSON.stringify(metrics)).toBe(0);
          }

          await page.screenshot({
            path: testInfo.outputPath(`${route.slice(1).replaceAll('/', '__')}__${lang}__${viewport.name.replaceAll(' ', '-')}.png`),
            fullPage: false
          });
        });
      }
    }
  }
});
