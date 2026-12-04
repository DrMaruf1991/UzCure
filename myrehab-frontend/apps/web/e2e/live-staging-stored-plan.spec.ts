import { expect, test } from '@playwright/test';
import { enterWorkspace } from './support/workspace-entry';
import type { PlanCondition } from '../src/lib/plan-condition';

// Inspect existing staging artifacts. This test must never purchase generation.
const jobs: Record<string, string> = JSON.parse(process.env.UZCURE_REVIEW_JOBS ?? '{}');
const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? '';
for (const [language, jobId] of Object.entries(jobs)) {
  test(`stored staging plan retains all content after opening sections (${language})`, async ({ page }) => {
    test.skip(process.env.PLAYWRIGHT_BASE_URL !== 'https://staging.uzcure.com' || api !== 'https://api-staging.uzcure.com/api', 'staging only');
    test.setTimeout(90_000);
    expect(jobId).toMatch(/^[0-9a-f]{32}$/);
    let generationAttempts = 0;
    await page.route('**/plans/jobs', async route => {
      if (route.request().method() === 'POST') { generationAttempts++; await route.abort(); }
      else await route.continue();
    });
    await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
    await enterWorkspace(page, 'doctor', /\/dashboard/);
    await page.goto(`/dashboard/composer?job_id=${jobId}`);
    const workspace = page.getByTestId('plan-workspace');
    await expect(workspace).toBeVisible({ timeout: 30_000 });
    const condition = async (): Promise<PlanCondition> => JSON.parse((await workspace.getAttribute('data-plan-condition')) ?? '{}');
    await expect.poll(async () => (await condition()).fields).toBeTruthy();
    const before = await condition();
    test.info().annotations.push({ type: 'before-opening', description: JSON.stringify({ folded: before.folded, lost: before.lost.map(x => x.path) }) });
    await page.locator('[data-expand-all]').click();
    await expect.poll(async () => (await condition()).folded).toEqual([]);
    await expect.poll(async () => (await condition()).lost).toEqual([]);
    await expect(workspace).toHaveAttribute('data-plan-lost', '0');
    expect(generationAttempts).toBe(0);
    test.info().annotations.push({ type: 'stored-job', description: jobId });
  });
}
