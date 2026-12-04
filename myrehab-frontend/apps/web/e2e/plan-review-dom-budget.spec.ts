import { expect, test, type Page } from '@playwright/test';

import { asEnglishRead, openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * UI-R4 (roots ledger 2026-10-11). WHAT IS MOUNTED IS WHAT IS SHOWN, AND THE
 * DECISION IS ALWAYS REACHABLE.
 *
 * Staging (web afa8373c) kept every review record, finding form and approve /
 * reject form inside one collapsed <details> ("Safety & review"), fully
 * mounted: stroke 281 hidden controls against 125 rendered (85% of the DOM
 * hidden), the page growing to 29.6 screens when opened, and the rejection
 * reason field unreachable until the doctor found the disclosure.
 * Invariants, on every view the screen offers (each tab):
 *   - controls mounted but not rendered are at most 10% of those rendered;
 *   - the decision's own fields are reachable from the bar in one action.
 */
const CONTROLS = 'button, input:not([type="hidden"]), textarea, select, summary, [role="radio"], [role="checkbox"], [role="switch"]';

async function census(page: Page) {
  return page.locator('[data-testid="plan-workspace"]').evaluate((root, selector) => {
    const all = [...root.querySelectorAll(selector)];
    const rendered = all.filter((node) => (node as HTMLElement).checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true })).length;
    return { rendered, hidden: all.length - rendered };
  }, CONTROLS);
}

for (const plan of STAGING_PLANS) {
  test(`${plan}: hidden-mounted controls stay within 10% of rendered on every view; the decision is one action away`, async ({ page }) => {
    const job = asEnglishRead(releaseJob(plan));
    const served = await serveStagingPlan(page, job);
    await openStagingPlan(page, job);
    const tabs = await page.locator('[role="tab"][data-plan-nav]').evaluateAll((nodes) => nodes.map((node) => node.getAttribute('data-plan-nav')!));
    const views = tabs.length ? tabs : ['(single page)'];
    for (const view of views) {
      if (tabs.length) {
        await page.locator(`[role="tab"][data-plan-nav="${view}"]`).click();
        await expect(page.locator(`[role="tab"][data-plan-nav="${view}"]`)).toHaveAttribute('aria-selected', 'true');
      }
      const { rendered, hidden } = await census(page);
      expect(hidden, `${plan} ${view}: ${hidden} controls mounted but hidden against ${rendered} rendered`).toBeLessThanOrEqual(Math.floor(rendered * 0.1));
    }
    /* Back to the first view; the bar's Reject brings its reason field into view. */
    if (tabs.length) await page.locator(`[role="tab"][data-plan-nav="${tabs[0]}"]`).click();
    await page.locator('[data-bar-action="reject"]').click();
    await expect(page.locator('#rejection-reason')).toBeVisible();
    await expect(page.locator('#approval-note')).toBeVisible();
    expect(served.edits).toEqual([]);
  });
}
