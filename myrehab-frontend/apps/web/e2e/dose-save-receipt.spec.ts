import { expect, test } from '@playwright/test';
import { mockRehabApi, PLAN_JOB } from './fixtures/rehab-generation';

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const status of [200, 409]) {
    test(`dose editor waits for receipt and preserves refused input ${language} ${status}`, async ({ page }) => {
      await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
      await mockRehabApi(page);
      let release!: () => void;
      const pending = new Promise<void>(resolve => { release = resolve; });
      let requests = 0;
      await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, async route => {
        requests++;
        await pending;
        await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(status === 200
          ? { job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' }
          : { detail: 'Revision conflict' }) });
      });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      await expect(page.getByTestId('plan-workspace')).toBeVisible();
      await page.locator('[data-plan-nav="phases"]').click();
      const row = page.locator('[data-exercise-row]').first();
      await row.locator('[data-exercise-edit]').click();
      const form = row.locator('[data-dose-form]');
      await form.locator('[name="reps"]').fill('17');
      await form.locator('button[type="submit"]').click();
      try {
        await expect.poll(() => requests).toBe(1);
        await expect(form).toBeVisible();
        await expect(form.locator('[name="reps"]')).toHaveValue('17');
        await expect(form.locator('button[type="submit"]')).toBeDisabled();
      } finally { release(); }
      if (status === 200) {
        await expect(form).toHaveCount(0);
        await expect(row.locator('[data-exercise-dose]')).toContainText('17');
      } else {
        await expect(form).toBeVisible();
        await expect(form.locator('[name="reps"]')).toHaveValue('17');
        await expect(form.locator('button[type="submit"]')).toBeEnabled();
      }
      expect(requests).toBe(1);
    });
  }
}
