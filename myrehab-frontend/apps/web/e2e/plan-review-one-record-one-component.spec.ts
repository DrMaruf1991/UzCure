import { expect, test } from '@playwright/test';

import { asEnglishRead, openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * UI-R1 (roots ledger 2026-10-11). ONE SERVER REVIEW RECORD, ONE COMPONENT.
 *
 * Staging (web afa8373c) drew the server's `review.decision_queue` AND a list
 * it built itself from `result.findings` (client grouping, its own radios):
 * stroke showed 30 queue rows plus 40 finding rows, and three counts for one
 * review (40 in the index, 30 in the queue, 48 elsewhere). The invariant:
 *   - every queue task is drawn exactly once, and the decision it allows is
 *     made inside that task's own record (no second form elsewhere);
 *   - no element draws a server finding outside its queue task;
 *   - every review count on screen is a value of review.counts.
 * Replayed on the four real staging plans; no write reaches any server.
 */
type Task = { id: string; kind: string; finding_ids: string[]; allowed_actions: string[] };
const DISPOSITIONS = ['acknowledged', 'amended', 'stopped'];

for (const plan of STAGING_PLANS) {
  test(`${plan}: each review record is drawn once, decided in place, counted by the server`, async ({ page }) => {
    const job = asEnglishRead(releaseJob(plan));
    const review = job.review as { decision_queue: Task[]; counts: Record<string, unknown> };
    const served = await serveStagingPlan(page, job);
    await openStagingPlan(page, job);
    /* Base kept the queue behind a collapsed layer; open it if it is there,
       so the comparison is about what is drawn, not about a closed disclosure. */
    const layer = page.locator('[data-review-layer-toggle]');
    if (await layer.count()) await layer.first().click();
    /* The tabbed screen holds the queue on its Evidence & review tab. */
    const reviewTab = page.locator('[role="tab"][data-plan-nav="review"]');
    if (await reviewTab.count()) await reviewTab.click();
    await expect(page.locator('[data-review-task]').first()).toBeVisible();

    const drawn = await page.evaluate((tasks) => {
      const root = document.querySelector('[data-testid="plan-workspace"]')!;
      const visible = (node: Element) => (node as HTMLElement).checkVisibility();
      return tasks.map((task) => {
        const records = [...root.querySelectorAll(`[data-review-task="${CSS.escape(task.id)}"]`)].filter(visible);
        const record = records[0] ?? null;
        /* Any rendered radio deciding one of this task's findings, wherever it is. */
        const radios = task.finding_ids.flatMap((id) => [...root.querySelectorAll(`[role="radio"][data-decision-for="${CSS.escape(id)}"], [data-finding="${CSS.escape(id)}"] [type="radio"], [data-decision-for="${CSS.escape(id)}"] [type="radio"]`)]).filter(visible);
        const outside = radios.filter((radio) => !record || !record.contains(radio)).length;
        const inside = radios.filter((radio) => record && record.contains(radio)).length;
        return { id: task.id, records: records.length, inside, outside };
      });
    }, review.decision_queue);
    for (const row of drawn) expect(row.records, `${plan}: task ${row.id} drawn ${row.records} times`).toBe(1);
    for (const row of drawn) expect(row.outside, `${plan}: task ${row.id} decided outside its record`).toBe(0);
    for (const task of review.decision_queue.filter((item) => item.finding_ids.length && item.allowed_actions.some((action) => DISPOSITIONS.includes(action)))) {
      expect(drawn.find((row) => row.id === task.id)!.inside, `${plan}: task ${task.id} (${task.kind}) offers its decision inside its record`).toBeGreaterThan(0);
    }

    /* No second list of the same server findings. */
    const strayFindings = await page.evaluate(() => {
      const root = document.querySelector('[data-testid="plan-workspace"]')!;
      return [...root.querySelectorAll('[data-finding]')].filter((node) => (node as HTMLElement).checkVisibility() && !node.closest('[data-review-task]')).length;
    });
    expect(strayFindings, `${plan}: finding records drawn outside the server queue`).toBe(0);
    await expect(page.locator('[data-verification-findings]')).toHaveCount(0);

    /* Every review count shown is the server's. */
    const counts = new Set(Object.values(review.counts).flatMap((value) => (typeof value === 'number' ? [value] : Object.values(value as Record<string, number>))));
    const navCount = await page.locator('[data-plan-nav="findings"]').count();
    if (navCount) {
      const text = (await page.locator('[data-plan-nav="findings"]').innerText()).replace(/\D+/g, ' ').trim();
      for (const value of text.split(' ').filter(Boolean)) expect(counts.has(Number(value)), `${plan}: index count ${value} is not a review count`).toBe(true);
    }
    const sectionCount = page.locator('[data-section-count="findings"]');
    if (await sectionCount.count()) expect(counts.has(Number((await sectionCount.innerText()).replace(/\D+/g, '')))).toBe(true);
    /* plan-review/1.2.0: the panel holds the decisions; the count is said once, in Doctor attention. */
    await expect(page.locator('[data-plan-review-queue]')).toHaveAttribute('data-review-decisions', String((review.decision_queue as unknown[]).length));
    await page.locator('[role="tab"][data-plan-nav="overview"]').click();
    await expect(page.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(review.counts.total));
    expect(served.edits).toEqual([]);
  });
}
