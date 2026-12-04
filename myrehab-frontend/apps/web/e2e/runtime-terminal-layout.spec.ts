import { expect, test } from '@playwright/test';
import { RUN_JOB, heldJob, mockRehabApi } from './fixtures/rehab-generation';

// Existing live-state replay clipped the hold below a 1280x720 Chrome frame.
for (const viewport of [
  { width: 1280, height: 720 }, { width: 1366, height: 768 },
  { width: 911, height: 512 }, { width: 1440, height: 900 },
]) {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    test(`clinical hold stays readable at ${viewport.width}x${viewport.height} in ${lang}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
      await mockRehabApi(page, { job: heldJob() });
      await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
      const outcome = page.locator('[data-progression-outcome="clinical_review_required"]');
      await expect(outcome).toBeVisible();
      await expect(outcome.locator('[data-outcome-body]')).toBeInViewport({ ratio: 1 });
      const action = outcome.locator('[data-outcome-action]');
      await expect(action).toHaveCount(1);
      await action.scrollIntoViewIfNeeded();
      await expect(action).toBeInViewport({ ratio: 1 });
      const finalDetail = outcome.locator('[data-progression-detail] [data-detail-item]').last();
      await finalDetail.scrollIntoViewIfNeeded();
      await expect(finalDetail).toBeInViewport({ ratio: 1 });
      const dimensions = await page.evaluate(() => ({
        width: document.documentElement.scrollWidth, viewport: innerWidth,
        height: document.documentElement.scrollHeight, viewportHeight: innerHeight,
      }));
      expect(dimensions.width).toBeLessThanOrEqual(dimensions.viewport);
    });
  }
}
