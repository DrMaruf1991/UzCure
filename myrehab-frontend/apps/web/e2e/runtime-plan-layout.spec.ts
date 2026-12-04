import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

test.describe.configure({ mode: 'parallel' });
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const [width, height] of [[1366, 768], [1440, 900], [1536, 864], [1600, 900], [1920, 1080]]) {
    test(`plan fits the viewport: ${language} ${width}x${height}`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height });
      await page.addInitScript((lang) => localStorage.setItem('myrehab_lang', lang), language);
      await mockRehabApi(page, { job: planJob() });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      await expect(page.locator('[data-screen="plan"]')).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      const measurement = await page.evaluate(() => {
        const viewport = document.documentElement.clientWidth;
        const overflowing = [...document.querySelectorAll<HTMLElement>('.uz-app main, .uz-app main *')]
          .filter(el => el.getBoundingClientRect().width && el.getBoundingClientRect().right > viewport + 1)
          .slice(0, 20).map(el => ({ element: `${el.tagName}.${el.className}`,
            right: el.getBoundingClientRect().right, width: el.getBoundingClientRect().width,
            minWidth: getComputedStyle(el).minWidth, grid: getComputedStyle(el).gridTemplateColumns }));
        return { viewport, documentWidth: document.documentElement.scrollWidth, overflowing };
      });
      await testInfo.attach('layout-measurement', { body: JSON.stringify(measurement), contentType: 'application/json' });
      expect(measurement, JSON.stringify(measurement)).toMatchObject({ overflowing: [] });
      expect(measurement.documentWidth).toBeLessThanOrEqual(measurement.viewport);
    });
  }
}
