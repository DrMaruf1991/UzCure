import { expect, test } from '@playwright/test';

import { auditPaintedGradientContrast } from './support/painted-contrast';
import { workspaceContext } from './support/workspace-session';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8000/api';

const locales = ['uz', 'uz-Cyrl', 'ru', 'en'] as const;
const themes = ['light', 'dark'] as const;

async function setPreferences(page: import('@playwright/test').Page, locale: string, theme: string) {
  await page.addInitScript(
    ({ language, colorScheme }) => {
      localStorage.setItem('myrehab_lang', language);
      localStorage.setItem('uzcure.theme', colorScheme);
    },
    { language: locale, colorScheme: theme },
  );
}

test.describe('painted gradient contrast — not axe CSS-color inference', () => {
  test.describe.configure({ timeout: 180_000 });

  for (const locale of locales) {
    for (const theme of themes) {
      test(`public landing and sign-in clear painted-pixel AA in ${locale} ${theme}`, async ({ page }, testInfo) => {
        await setPreferences(page, locale, theme);
        for (const route of ['/', '/login']) {
          await page.goto(`${basePath}${route}`, { waitUntil: 'networkidle' });
          await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
          const name = `public-${route === '/' ? 'landing' : 'login'}-${locale}-${theme}`;
          await auditPaintedGradientContrast(page, testInfo, name);
        }
      });
    }
  }

  for (const role of ['doctor', 'patient'] as const) {
    for (const locale of locales) {
      for (const theme of themes) {
        test(`${role} workspace clears painted-pixel AA in ${locale} ${theme}`, async ({ browser }, testInfo) => {
          const context = await workspaceContext(browser, role, apiBase, basePath, locale);
          await context.addInitScript((colorScheme) => localStorage.setItem('uzcure.theme', colorScheme), theme);
          const page = await context.newPage();
          try {
            await page.goto(`${basePath}/dashboard`, { waitUntil: 'domcontentloaded' });
            await page.waitForLoadState('load');
            await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
            await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
            await page.waitForTimeout(1200);
            await auditPaintedGradientContrast(page, testInfo, `workspace-${role}-${locale}-${theme}`, {
              requireGradientText: false,
            });
          } finally {
            await context.close();
          }
        });
      }
    }
  }
});
