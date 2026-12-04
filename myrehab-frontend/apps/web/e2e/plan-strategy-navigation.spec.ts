import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

/* The plan's strategy stays readable, and the phase timeline is the way into
   each phase's prescriptions (the owner's reference, 2026-09-28): each phase's
   goal is listed under the goals, and a timeline segment moves to its phase. */
test('supporting strategy stays accessible and phase navigation opens the actual prescriptions', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
  await page.locator('[data-uz-loader]').waitFor({ state: 'hidden' });
  const goals = page.locator('#goals [data-phase-goals]');
  await expect(goals).toBeVisible();
  await expect(goals.locator('[data-phase-goal]')).toHaveCount(planJob().result.phases.length);
  const segments = page.locator('[data-plan-timeline-bar] [data-phase-segment]');
  const index = (await segments.count()) - 1;
  const phase = segments.last();
  await phase.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator(`#plan-phase-${index}`)).toBeVisible();
  await expect(page.locator(`#plan-phase-${index}`)).toBeInViewport();
  await expect(phase).toHaveAttribute('aria-current', 'step');
});
