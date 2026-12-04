/* EACH ATTENTION ITEM: PROBLEM, CONTEXT, ACTION, STATE (2026-09-26).
 * The review rail lists what the doctor still has to decide. Each item says
 * whether approval waits on it, what it is, why, and offers a way to it. */
import { expect, test } from '@playwright/test';

import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`every attention item states its state and leads to where it is resolved (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
    await mockRehabApi(page, { job: planJob() });
    await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    const items = page.locator('#plan-attention [data-attention]');
    expect(await items.count()).toBeGreaterThan(0);
    for (const item of await items.all()) {
      await expect(item.locator('[data-attention-state]')).not.toHaveText('');
      await expect(item.locator('[data-attention-problem]')).not.toHaveText('');
      await expect(item.locator('[data-attention-go]')).toBeVisible();
    }
    const interactions = page.locator('#plan-attention [data-attention="interactions"]');
    if (await interactions.count()) {
      await expect(interactions.locator('[data-attention-state]')).toHaveAttribute('data-attention-state', 'required');
      await interactions.locator('[data-attention-go]').click();
      await expect(page.locator('#interactions')).toBeInViewport();
    }
  });
}
