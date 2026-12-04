import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

/* The decision never jumps. It used to wait for a second corpus (the plan
   language's labels) and appear late; labels now follow the interface language
   (PlanDocumentLocale), so there is nothing to wait for: the decision renders
   with the plan, in the reader's language, and never shifts. */
test('the decision renders with the plan, in the interface language, and never shifts', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('uzcure.lang', 'en');
    localStorage.setItem('myrehab_lang', 'en');
    (window as unknown as { decisionShifts: number[] }).decisionShifts = [];
    new PerformanceObserver(list => {
      for (const entry of list.getEntries()) {
        const shift = entry as PerformanceEntry & { value: number; hadRecentInput: boolean; sources: { node?: Element }[] };
        if (!shift.hadRecentInput && shift.sources?.some(source => source.node?.closest?.('#plan-decision'))) (window as unknown as { decisionShifts: number[] }).decisionShifts.push(shift.value);
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
  await mockRehabApi(page, { job: planJob({ output_language: 'uz-Cyrl' }) });
  const writes: string[] = [];
  page.on('request', request => { if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) writes.push(request.url()); });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('#plan-decision')).toBeVisible({ timeout: 60_000 });
  await expect(page.locator('[data-plan-language-state="loading"]')).toHaveCount(0);
  await expect(page.locator('#plan-decision-title')).toHaveText('Safety decision');
  await expect(page.getByTestId('plan-workspace')).toHaveAttribute('lang', 'en');
  await expect(page.getByTestId('plan-workspace')).toHaveAttribute('data-plan-language', 'uz-Cyrl');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
  expect(await page.evaluate(() => (window as unknown as { decisionShifts: number[] }).decisionShifts)).toEqual([]);
  expect(writes).toEqual([]);
});
