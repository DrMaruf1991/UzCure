import { expect, test, type Page } from '@playwright/test';

import { openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * UI-R3 (roots ledger 2026-10-11). ONE COMPACT EXERCISE ROW.
 *
 * Staging (web afa8373c) boxed every state of an exercise inside its row: an
 * unbound-media panel with three buttons, a "not stated / State" item per
 * dose field, a registry "not recorded" card and a guidance bar: rows of
 * 386-479 px at 1366x768, 12-13 controls each, 51-57% of the row boilerplate
 * repeated on every row.
 * Invariants at 1366x768, every exercise of the real staging plans:
 *   - median row height at most 160 px;
 *   - at most three controls per row besides the inputs for dose fields the
 *     server says are missing (expand, media, actions);
 *   - no interface sentence (16+ characters, not the plan's own data) is
 *     repeated on three or more rows.
 */
test.use({ viewport: { width: 1366, height: 768 } });
const CONTROLS = 'button, input:not([type="hidden"]), textarea, select, summary, [role="radio"], [role="checkbox"]';

async function showAllExercises(page: Page) {
  const tab = page.locator('[role="tab"][data-plan-nav="rehab"]');
  if (await tab.count()) await tab.click();
  const all = page.locator('[data-phase-all]');
  if (await all.count()) await all.click();
}

for (const plan of STAGING_PLANS) {
  test(`${plan}: rows are compact, carry few controls and no repeated boilerplate`, async ({ page }) => {
    const job = releaseJob(plan);
    const review = job.review as { exercises: Array<{ path: string; dose: Record<string, { state: string }> }> };
    await serveStagingPlan(page, job);
    await openStagingPlan(page, job);
    await showAllExercises(page);
    await expect(page.locator('[data-exercise-path="phases.0.exercises.0"]')).toBeVisible();
    const rows = await page.locator('[data-exercise-path]').evaluateAll((nodes, selector) => nodes.map((node) => {
      const visible = (element: Element) => (element as HTMLElement).checkVisibility();
      const controls = [...node.querySelectorAll(selector)].filter(visible);
      const doseInputs = controls.filter((control) => control.closest('[data-dose-state="missing"]')).length;
      /* Interface sentences: everything drawn in the row except the plan's own
         values (name, dose, frequency, supervision). */
      const chrome = [...node.querySelectorAll('*')].filter((element) => visible(element) && !element.closest('[data-exercise-name], [data-dose-summary], [data-exercise-frequency], [data-exercise-supervision], [data-exercise-setup]') && element.childElementCount === 0)
        .map((element) => (element as HTMLElement).innerText.replace(/\s+/g, ' ').trim()).filter((value) => value.length >= 16);
      return { path: node.getAttribute('data-exercise-path')!, height: Math.round(node.getBoundingClientRect().height), controls: controls.length, doseInputs, chrome: [...new Set(chrome)] };
    }), CONTROLS);
    expect(rows.length).toBe(review.exercises.length);
    const heights = rows.map((row) => row.height).sort((a, b) => a - b);
    const median = heights[Math.floor((heights.length - 1) / 2)];
    expect(median, `${plan}: row heights ${heights.join(', ')}`).toBeLessThanOrEqual(160);
    for (const row of rows) {
      const missing = Object.values(review.exercises.find((item) => item.path === row.path)!.dose).filter((dose) => dose.state === 'missing').length;
      expect(row.controls - row.doseInputs, `${plan} ${row.path}: ${row.controls} controls (${row.doseInputs} dose inputs)`).toBeLessThanOrEqual(3);
      expect(row.doseInputs, `${plan} ${row.path}: no more dose inputs than missing fields`).toBeLessThanOrEqual(missing);
    }
    const seen = new Map<string, number>();
    for (const row of rows) for (const value of row.chrome) seen.set(value, (seen.get(value) ?? 0) + 1);
    const repeated = [...seen.entries()].filter(([, n]) => n >= 3).map(([value, n]) => `${n}x "${value.slice(0, 70)}"`);
    expect(repeated, `${plan}: interface text repeated on 3+ rows`).toEqual([]);
  });
}
