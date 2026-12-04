import { expect, test, type Page } from '@playwright/test';

import { openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * UI-R5 (roots ledger 2026-10-11). ONE COMPACT HEAD, THE PRESCRIPTION IN THE
 * FIRST SCREEN, NO FACT DRAWN TWICE IN ONE VIEWPORT.
 *
 * Staging (web afa8373c) drew the same plan facts in a strip, a head, a stat
 * line, a phase timeline and a section index, and the first exercise sat at
 * 1.5-2.2 screens at 1366x768 (stroke: 1075 px into a 688 px pane).
 * Invariants at 1366x768, on the real staging plans:
 *   - the prescription view's first exercise row starts inside the first
 *     screen of the plan's scroller, above the decision bar;
 *   - within the first screen of the opening view and of the prescription
 *     view, no visible text of 12+ characters is drawn by two elements.
 */
test.use({ viewport: { width: 1366, height: 768 } });

async function firstScreenDuplicates(page: Page) {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="plan-workspace"]')!;
    const pane = document.querySelector('[data-rehab-workflow]') as HTMLElement | null;
    const top = pane ? pane.getBoundingClientRect().top : 0;
    const bottom = top + (pane ? pane.clientHeight : innerHeight);
    const norm = (value: string | null | undefined) => (value || '').replace(/\s+/g, ' ').trim();
    const boxes = [...root.querySelectorAll('*')].filter((node) => {
      const box = node.getBoundingClientRect();
      return (node as HTMLElement).checkVisibility() && box.width > 2 && box.height > 2 && box.bottom > top && box.top < bottom;
    }) as HTMLElement[];
    const textOf = new Map(boxes.map((node) => [node, norm(node.innerText)]));
    const counts = new Map<string, number>();
    for (const node of boxes) {
      const value = textOf.get(node)!;
      if (value.length < 12) continue;
      /* A column value repeated down a table is each row's own fact. */
      if (node.closest('[data-exercise-dose], [data-exercise-frequency], [data-exercise-supervision]')) continue;
      const parent = node.parentElement as HTMLElement | null;
      if (parent && textOf.get(parent) === value) continue;
      counts.set(value, (counts.get(value) ?? 0) + 1);
    }
    return [...counts.entries()].filter(([, n]) => n > 1).map(([value, n]) => `${n}x "${value.slice(0, 80)}"`);
  });
}

for (const plan of STAGING_PLANS) {
  test(`${plan}: the first exercise is in the first screen and no fact is drawn twice there`, async ({ page }) => {
    const job = releaseJob(plan);
    await serveStagingPlan(page, job);
    await openStagingPlan(page, job);
    expect(await firstScreenDuplicates(page), `${plan}: duplicated text in the opening view's first screen`).toEqual([]);

    /* The prescription view: the Rehabilitation tab, or (base) the phases section. */
    const tab = page.locator('[role="tab"][data-plan-nav="rehab"]');
    if (await tab.count()) await tab.click();
    const row = page.locator('[data-exercise-path="phases.0.exercises.0"]');
    await expect(row).toBeVisible();
    const geometry = await row.evaluate((node) => {
      const pane = document.querySelector('[data-rehab-workflow]') as HTMLElement;
      const bar = document.querySelector('[data-plan-decision-bar]') as HTMLElement | null;
      const offset = node.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
      return { offset: Math.round(offset), screen: pane.clientHeight - (bar ? bar.getBoundingClientRect().height : 0) };
    });
    expect(geometry.offset, `${plan}: first exercise at ${geometry.offset}px; the first screen ends at ${geometry.screen}px`).toBeLessThan(geometry.screen);
    expect(await firstScreenDuplicates(page), `${plan}: duplicated text in the prescription view's first screen`).toEqual([]);
  });
}
