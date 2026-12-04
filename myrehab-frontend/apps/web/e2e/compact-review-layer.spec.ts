import { expect, test } from '@playwright/test';
import acuteJob from '../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json';
import { mockRehabApi, PLAN_JOB, SESSION } from './fixtures/rehab-generation';

// Projection fixtures only: no clinical approval or external provider calls.
// e1498120 / f2d8d5d1 (2026-10-11/13) replaced the review layer with ONE safety bar (plan-safety-bar.tsx):
// the same invariants, read through its own attributes; the leading concern is the bar's current acute line.
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`one compact safety layer preserves gates, tasks and keyboard targets ${language}`, async ({ page }) => {
    const job = { ...structuredClone(acuteJob), job_id: PLAN_JOB };
    const concern = 'Synthetic current concern requiring Doctor assessment';
    Object.assign(job.result.__meta.artifact.safety_review.concerns[0], { concern });
    const writes: string[] = [];
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job, jobs: [job] });
    await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic contract reviewer' }) }));
    await page.route('**/api/**', route => {
      if (route.request().method() === 'GET') return route.fallback();
      writes.push(route.request().method());
      return route.fulfill({ status: 500, contentType: 'application/json', body: '{}' });
    });
    await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
    const layer = page.locator('[data-plan-safety-bar]');
    const toggle = layer.locator('[data-plan-safety-toggle]');
    const queue = page.locator('[data-plan-review-queue]');
    const approve = page.locator('[data-bar-action="approve"]');
    await expect(layer).toHaveCount(1);
    await expect(toggle).toBeVisible();
    await expect(toggle.locator('[data-plan-current-acute]')).toContainText(concern);
    await expect(layer).not.toHaveAttribute('open', '');
    await expect(queue).not.toBeVisible();
    await expect(page.locator('[data-safety-review]')).not.toBeVisible();
    await expect(page.locator('#phases')).toBeVisible();
    await expect(approve).toBeDisabled();
    await expect(toggle.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(job.review.counts.total));
    expect((await layer.boundingBox())!.height).toBeLessThan(150);
    await toggle.focus();
    await page.keyboard.press('Enter');
    await expect(queue).toBeVisible();
    expect(await queue.locator('[data-review-task]').evaluateAll(nodes => nodes.map(node => node.getAttribute('data-review-task')))).toEqual(job.review.decision_queue.map(task => task.id));
    await expect(page.locator('[data-safety-review="ACUTE_ACTIVATION_REVIEW"]')).toBeVisible();
    const note = page.locator('[data-acute-note]');
    await note.fill('Unsaved local review note');
    await toggle.click();
    await expect(queue).not.toBeVisible();
    await page.evaluate(() => { window.location.hash = 'safety'; });
    await expect(layer).toHaveAttribute('open', '');
    await expect(page.locator('#plan-safety-bar')).toBeVisible();
    await expect(note).toHaveValue('Unsaved local review note');
    await expect(approve).toBeDisabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)).toBe(false);
    expect(writes).toEqual([]);
  });
}
