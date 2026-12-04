import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { mockRehabApi, PLAN_JOB, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

// Chrome's actual partition default zoom preference; no CSS zoom, pinch or
// deviceScaleFactor. See Chromium chrome_zoom_level_prefs.cc GetPartitionKey:
// https://chromium.googlesource.com/chromium/src/+/3b81a4d7142d0a1061a6a3c862040fabc44fab6d/chrome/browser/ui/zoom/chrome_zoom_level_prefs.cc
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) for (const zoom of [1, 1.25, 1.5, 2]) {
  test(`doctor workspace real Chrome zoom ${zoom * 100}% ${language}`, async ({ playwright }, testInfo) => {
    const profile = testInfo.outputPath('chrome-profile');
    mkdirSync(join(profile, 'Default'), { recursive: true });
    writeFileSync(join(profile, 'Default', 'Preferences'), JSON.stringify({ partition: { default_zoom_level: { x: Math.log(zoom) / Math.log(1.2) } } }));
    const context = await playwright.chromium.launchPersistentContext(profile, {
      channel: 'chrome', headless: true, viewport: null, baseURL: process.env.PLAYWRIGHT_BASE_URL,
      // Retire inherited device emulation from the test project's defaults.
      deviceScaleFactor: undefined, isMobile: undefined, screen: undefined,
      args: ['--window-size=1366,768'],
    });
    try {
      await context.route('**/*', route => {
        const host = new URL(route.request().url()).hostname;
        return ['127.0.0.1', 'localhost', 'api-staging.uzcure.com', 'staging.uzcure.com'].includes(host) ? route.continue() : route.abort('blockedbyclient');
      });
      const page = context.pages()[0] || await context.newPage();
      await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), language);
      const job = planJob();
      await mockRehabApi(page, { job: { ...job, review: syntheticPlanReview(job.result) } });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      const workspace = page.locator('[data-plan-workstation]');
      await expect(workspace).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      const metrics = await page.evaluate(() => ({ dpr: devicePixelRatio, innerWidth, outerWidth, visualScale: visualViewport!.scale,
        overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth }));
      expect(metrics.dpr).toBeCloseTo(zoom, 2);
      expect(metrics.visualScale, 'pinch scale must remain unchanged').toBe(1);
      expect(metrics.outerWidth).toBe(1366);
      expect(metrics.overflow).toBeLessThanOrEqual(1);
      const summary = workspace.locator('[data-plan-safety-toggle]');
      await summary.focus();
      await expect(summary).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(workspace.locator('[data-plan-safety-bar]')).toHaveAttribute('open', '');
      await page.keyboard.press('Enter');
      await expect(workspace.locator('[data-plan-safety-bar]')).not.toHaveAttribute('open', '');
      const approval = workspace.locator('[data-bar-action="approve"]');
      await approval.scrollIntoViewIfNeeded();
      const bounds = await approval.boundingBox();
      expect(bounds).not.toBeNull();
      expect(bounds!.x).toBeGreaterThanOrEqual(-1);
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(metrics.innerWidth + 1);
      await testInfo.attach('actual-browser-zoom', { body: JSON.stringify(metrics), contentType: 'application/json' });
      await testInfo.attach('zoom-workstation', { body: await page.screenshot(), contentType: 'image/png' });
    } finally { await context.close(); }
  });
}
