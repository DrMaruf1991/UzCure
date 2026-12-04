import { expect, test } from '@playwright/test';
import { PLAN_JOB, PLAN_RESULT, mockRehabApi, planJob } from './fixtures/rehab-generation';


test('dose adjustment metadata is explicitly historical after a clinician edit', async ({ page }) => {
  const result = structuredClone(PLAN_RESULT);
  const exercise = result.phases[0].exercises[0];
  Object.assign(exercise, { duration_minutes: 3 });
  Object.assign(result.__meta, {
    exercise_provenance: [{ phase_number: 1, index: 0, name: exercise.name, exercise_id: 'STS-001' }],
  });
  result.__meta.safety.clamps = [{ exercise_id: 'STS-001', changes: ['duration 3->10'] }];
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: planJob({ result, edit_count: 1 }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const row = page.locator('[data-exercise-row]').filter({ hasText: exercise.name });
  // Historical adjustment detail belongs to the exercise's on-demand guidance.
  await row.locator('[data-exercise-expand]').click();
  await expect(row.locator('[data-exercise-adjusted-label]')).toHaveText('Adjustment recorded at generation');
  await expect(row.locator('[data-exercise-adjusted]')).toContainText('duration adjusted from 3 to 10');
  await expect(row).not.toContainText('Normalized to the registry dose range');
});

for (const duration of ['Weeks 4-6', 'Недели 4-6', '4-6 hafta', '4-6 ҳафта']) {
  test(`phase timeline preserves the recorded starting week: ${duration}`, async ({ page }) => {
    const result = structuredClone(PLAN_RESULT);
    result.phases = [result.phases[0]];
    result.phases[0].duration = duration;
    Object.assign(result.phases[0], { duration_days: null });
    result.plan_metadata.total_duration_weeks = 6;
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
    await mockRehabApi(page, { job: planJob({ result }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    /* One phase draws no timeline; the recorded starting week is kept on the
       phase itself. A duration that states its week range is shown in the
       plan's own words, once (R9, 9134b069): never re-derived from week 1. */
    await expect(page.locator('[data-plan-timeline]')).toHaveCount(0);
    await expect(page.locator('#plan-phase-0 [data-phase-duration]')).toHaveText(duration);
    await expect(page.locator('#plan-phase-0 [data-phase-duration]')).not.toContainText('1-3');
  });
}
