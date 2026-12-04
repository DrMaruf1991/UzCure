import { expect, test } from '@playwright/test';

import { asEnglishRead, openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * ZERO SILENT FIELD LOSS ON EVERY TAB (web r9, review-tab field loss).
 *
 * The plan screen states its own condition (data-plan-condition,
 * lib/plan-condition.ts): every prose string of every rendered plan field is
 * looked for in the screen's text, and a string that is not there is named by
 * its path. Only the tab in view is mounted (UI-R4), so a field on another tab
 * is folded, not lost; on its own tab it must be drawn. Measured on the four
 * real staging plans read through the release engine, in all four interface
 * languages, on all five tabs. The review projection (data-review-lost) is
 * measured the same way.
 */
const TABS = ['overview', 'rehab', 'safety', 'meds', 'review'] as const;
const LANGUAGES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

for (const plan of STAGING_PLANS) {
  for (const language of LANGUAGES) {
    test(`${plan} · ${language}: no plan field is lost on any tab`, async ({ page }) => {
      const job = asEnglishRead(releaseJob(plan));
      await serveStagingPlan(page, job, { language });
      await openStagingPlan(page, job);
      const root = page.getByTestId('plan-workspace');
      for (const tab of TABS) {
        const button = page.locator(`[role="tab"][data-plan-nav="${tab}"]`);
        if (!(await button.count())) continue;
        await button.click();
        await expect(root).toHaveAttribute('data-plan-tab', tab);
        /* The statement is read only once it measured THIS tab: a statement left
           from the previous tab read as clean (a stale read passed on e1498120). */
        await expect(root).toHaveAttribute('data-plan-measured-tab', tab);
        await expect.poll(async () => {
          const condition = JSON.parse((await root.getAttribute('data-plan-condition')) ?? '{"lost":["unmeasured"]}');
          return condition.lost;
        }, { message: `${plan} ${language} ${tab}: lost plan fields` }).toEqual([]);
        await expect(root, `${plan} ${language} ${tab}: lost review projection`).toHaveAttribute('data-review-lost', '0');
      }
    });
  }
}
