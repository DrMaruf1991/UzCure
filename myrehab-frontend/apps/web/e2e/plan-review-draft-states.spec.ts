/**
 * THE TWO DOCTOR-CONFIRMATION STATES, AS plan-review/1.2.0 STATES THEM (web r9).
 *
 * The pinned contract fixtures process_state_exercise_draft_unconfirmed and
 * process_state_timeline_unconfirmed carry them as EDITABLE NOTES (UI-R9): a
 * field the doctor completes in the plan and confirms by approving. They are
 * never review tasks and never block approval by themselves (the server's
 * readiness says `ready_for_decision`). The retired one-page screen drew a
 * checklist, a blocked approve and a separate confirm button for them; this
 * asserts the 1.2.0 screen, in all four interface languages:
 *   - the draft exercise is marked on its own row (Rehabilitation tab), the
 *     mark's body names it; no review task is drawn for it;
 *   - the programme length is marked on the head's duration, with its editor
 *     there; saving it is one revision-bound edit (POST /edit with
 *     expected_edit_count) of plan_metadata.total_duration_weeks;
 *   - approval stays as the server says (enabled).
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi, PLAN_JOB } from './fixtures/rehab-generation';
import { PLAN_REVIEW_QUEUE_COPY } from '../src/lib/plan-review-queue-copy';

const LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const fixture = (name: string) => ({ ...(JSON.parse(readFileSync(resolve(process.cwd(), 'contracts/plan-review/1.2.0/fixtures/jobs', `${name}.json`), 'utf8')) as Record<string, unknown>), job_id: PLAN_JOB });

async function open(page: Page, locale: string, job: Record<string, unknown>) {
  const edits: unknown[] = [];
  await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
  await mockRehabApi(page, { job });
  await page.route(`**/api/plans/jobs/${PLAN_JOB}/edit`, async (route) => {
    edits.push(route.request().postDataJSON());
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-tabs]')).toBeVisible();
  return edits;
}

test.describe('plan review: the draft exercise and the programme length are notes at their place', () => {
  test.skip(Boolean(process.env.PLAYWRIGHT_BASE_URL && !/127\.0\.0\.1|localhost/.test(process.env.PLAYWRIGHT_BASE_URL)), 'local fixture render only');

  for (const locale of LOCALES) {
    test(`a draft exercise is marked on its row, never a task, in ${locale}`, async ({ page }) => {
      const job = fixture('process_state_exercise_draft_unconfirmed');
      const edits = await open(page, locale, job);
      await page.locator('[role="tab"][data-plan-nav="rehab"]').click();
      const row = page.locator('[data-exercise-path="phases.0.exercises.0"]');
      const mark = row.locator('[data-plan-field-marker="note"]');
      await expect(mark).toHaveCount(1);
      await mark.locator('[data-field-note-toggle]').click();
      await expect(mark.locator('[data-field-note-body]')).toContainText(PLAN_REVIEW_QUEUE_COPY[locale].kinds.exercise_draft);
      await page.locator('[role="tab"][data-plan-nav="review"]').click();
      await expect(page.locator('[data-review-task]')).toHaveCount(0);
      await expect(page.locator('[data-bar-action="approve"]')).toBeEnabled();
      expect(edits).toEqual([]);
    });

    test(`the programme length is marked on the head's duration and edited there, in ${locale}`, async ({ page }) => {
      const job = fixture('process_state_timeline_unconfirmed');
      const edits = await open(page, locale, job);
      const duration = page.locator('[data-plan-duration]');
      await expect(duration.locator('[data-plan-field-marker="note"]')).toHaveCount(1);
      await duration.locator('[data-plan-field-marker="timeline"]').click();
      const editor = page.locator('[data-plan-timeline-editor] [data-timeline-confirm]');
      await expect(editor).toBeVisible();
      await editor.locator('[data-timeline-confirm-submit]').click();
      await expect.poll(() => edits.length).toBe(1);
      const body = edits[0] as { expected_edit_count: number; edited_result: { plan_metadata: Record<string, unknown> } };
      expect(body.expected_edit_count).toBe(0);
      expect(body.edited_result.plan_metadata.total_duration_weeks).toBeTruthy();
      await page.locator('[role="tab"][data-plan-nav="review"]').click();
      await expect(page.locator('[data-review-task]')).toHaveCount(0);
    });
  }
});
