/**
 * Patient 360 on the DEPLOYED staging site, in Google Chrome, read-only (owner rule 2026-10-18:
 * Chrome tests after every deployment). Runs only when pointed at staging:
 *
 *   PLAYWRIGHT_BASE_URL=https://staging.uzcure.com
 *   NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api
 *   UZCURE_NETWORK_ALLOW=staging.uzcure.com,api-staging.uzcure.com
 *   npx playwright test --project=google-chrome e2e/patient360-live.spec.ts
 *
 * Roster patients 166 (en), 167 (ru), 168 (uz), 169 (uz-Cyrl). Chart opens are spaced (the API
 * rate-limits bursts). Nothing is written.
 */
import { expect, test, type Page } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';
import { enterWorkspace } from './support/workspace-entry';

const base = process.env.PLAYWRIGHT_BASE_URL ?? '';
test.skip(!/staging\.uzcure\.com/.test(base), 'live Patient 360 check runs only against staging');
test.describe.configure({ mode: 'serial' });

const CORPUS = { en, ru, uz, 'uz-Cyrl': uzCyrl } as Record<string, Record<string, string>>;
const CASES = [
  { lang: 'en', patient: 166 },
  { lang: 'ru', patient: 167 },
  { lang: 'uz', patient: 168 },
  { lang: 'uz-Cyrl', patient: 169 },
] as const;
const WIDTHS = [
  { width: 1920, height: 1080 },
  { width: 1600, height: 900 },
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
  { width: 1280, height: 800 },
];

async function openChart(page: Page, lang: string, patient: number) {
  await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), lang);
  await page.addInitScript(() => {
    (window as unknown as { __cls: number }).__cls = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as unknown as Array<{ value: number; hadRecentInput: boolean }>) {
        if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
  await enterWorkspace(page, 'doctor', /\/dashboard/);
  await page.waitForTimeout(3000); // spacing: the API answers bursts with 429
  await page.goto(`${base}/dashboard/patient-chart?patient_id=${patient}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('#p360-patient-name')).toBeVisible({ timeout: 60_000 });
  await expect(page.locator('#p360-alerts')).toBeVisible();
  await page.waitForTimeout(2500); // every read of the first screen has landed
}

for (const { lang, patient } of CASES) {
  test(`live ${lang} (patient ${patient}): first screen stable, complete, in the reader's language`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await openChart(page, lang, patient);
    const c = CORPUS[lang];
    const cls = await page.evaluate(() => (window as unknown as { __cls: number }).__cls);
    expect(cls, 'layout shift on cold load').toBeLessThan(0.01);
    const cut = await page.locator('[data-recent-change-text]').evaluateAll((spans) =>
      spans.filter((s) => s.scrollWidth > s.clientWidth + 1 || getComputedStyle(s).textOverflow === 'ellipsis').length);
    expect(cut, 'recent-change lines cut').toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    const tabs = page.getByRole('tablist', { name: c.p360SectionsNav });
    for (const key of ['p360Tab_rehabilitation', 'p360Tab_history', 'p360Tab_medications', 'p360Tab_monitoring', 'p360Tab_outcomes', 'p360Tab_investigations', 'p360Tab_care_team', 'p360Tab_timeline']) {
      await expect(tabs.getByRole('tab', { name: c[key] })).toBeVisible();
    }
    if (lang !== 'en') {
      const main = page.getByRole('main');
      for (const english of ['Not recorded', 'Attention', 'Recent changes', 'Latest vital signs', 'Specialist']) {
        await expect(main, `English "${english}" in ${lang}`).not.toContainText(english);
      }
    }
    await expect(page.locator('[id="p360-education"]')).toHaveCount(1);
    const sizes = await page.evaluate(() => ({
      name: parseFloat(getComputedStyle(document.getElementById('p360-patient-name') as HTMLElement).fontSize),
      title: parseFloat(getComputedStyle(document.querySelector('h1') as HTMLElement).fontSize),
    }));
    expect(sizes.name).toBeGreaterThan(sizes.title);
    // same-document hash switches the tab
    await page.evaluate(() => { window.location.hash = '#p360-timeline'; });
    await expect(tabs.getByRole('tab', { name: c.p360Tab_timeline })).toHaveAttribute('aria-selected', 'true');
  });
}

test('live en: the five desktop widths keep the first screen whole and unshifted', async ({ page }) => {
  await openChart(page, 'en', 166);
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await page.waitForTimeout(400);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), `overflow at ${size.width}`).toBe(true);
    const attention = await page.locator('#p360-alerts').boundingBox();
    expect(attention && attention.y < size.height, `attention bar above the fold at ${size.width}`).toBe(true);
    const cut = await page.locator('[data-recent-change-text]').evaluateAll((spans) => spans.filter((s) => s.scrollWidth > s.clientWidth + 1).length);
    expect(cut, `cut lines at ${size.width}`).toBe(0);
  }
});
