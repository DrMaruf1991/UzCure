/* Media is optional under RG5. Approval follows the complete server review,
 * not a client-invented acceptance question. Whole synthetic exchanges came
 * from the actual PostgreSQL GET/atomic owners before any browser mock. */
import { expect, test, type Page } from '@playwright/test';
import { browserMediaExchange } from './fixtures/browser-variants';
import { SESSION } from './fixtures/rehab-generation';
import { API_GLOB, apiPath } from './support/local-api';
import en from '../src/locales/en.json';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

async function openJob(page: Page, emptySafety = false) {
  const captured = browserMediaExchange();
  const job = emptySafety ? captured.emptySafety.succeeded_job : captured.job;
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await page.route(API_GLOB, route => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/auth/me') return json({ id: SESSION.user_id, full_name: SESSION.display_name });
    if (path === `/plans/jobs/${job.job_id}`) return json(job);
    return json({}, 404);
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
  return { captured, job };
}

test('an optional demonstration can be added from Actions without creating an approval question', async ({ page }) => {
  const { job } = await openJob(page);
  expect(job.review?.exercises[0].media.state).toBe('not_required');
  expect(job.review?.exercises[1].media.state).toBe('unavailable');
  const asking = page.locator('[data-exercise-row][data-exercise-path="phases.0.exercises.1"]');
  await expect(asking.locator('[data-exercise-media-manager]')).toHaveCount(0);
  await expect(page.getByTestId('approve-activate')).toBeEnabled();
  await asking.locator('[data-exercise-menu]').click();
  await page.getByRole('menuitem', { name: en.planExAddVideo, exact: true }).click();
  await expect(asking.locator('[data-exercise-media-manager]')).toBeVisible();
  await expect(page.getByRole('button', { name: en.planMediaAcceptWithout, exact: true })).toHaveCount(0);
  await expect(page.getByTestId('approve-activate')).toBeEnabled();
});

test('the reviewed patient, master and revision travel with approval while optional media remains unanswered', async ({ page }) => {
  const { captured, job } = await openJob(page);
  let approvedBody: Record<string, unknown> | null = null;
  let calls = 0;
  await page.route(`**/plans/jobs/${job.job_id}/approve-activate`, async route => {
    calls++;
    approvedBody = route.request().postDataJSON();
    await route.fulfill({ status: captured.response.status, contentType: 'application/json', body: JSON.stringify(captured.response.body) });
  });
  await page.getByTestId('approve-activate').click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => approvedBody).toEqual({
    critical_safety_acknowledged: false,
    expected_edit_count: 2,
    expected_patient_id: 7,
    expected_master_revision: captured.request.expected_master_revision,
    finding_dispositions: [],
  });
  await expect(page.getByTestId('activation-receipt')).toBeVisible();
  expect(calls).toBe(1);
  expect(captured.response.body.reviewed_edit_count).toBe(2);
  expect(captured.response.body.activated_edit_count).toBe(2);
});

test('missing required safety content blocks approval independently of optional media', async ({ page }) => {
  const { captured, job } = await openJob(page, true);
  let calls = 0;
  await page.route('**/approve-activate', route => { calls++; return route.fulfill({ status: 500, body: '{}' }); });
  expect(captured.emptySafety.approve_response.status).toBe(409);
  expect(captured.emptySafety.approve_response.body.reason).toBe('REQUIRED_SECTION_BLANK');
  expect(job.review?.readiness.blockers).toEqual([{ reason: 'REQUIRED_SECTION_BLANK', details: { paths: ['safety_alerts'] }, resolution: 'edit' }]);
  await expect(page.getByTestId('approve-activate')).toBeDisabled();
  await page.locator('[data-plan-safety-toggle]').click();
  await expect(page.locator('[data-review-task-kind="required_content"]')).toBeVisible();
  const asking = page.locator('[data-exercise-row][data-exercise-path="phases.0.exercises.1"]');
  await asking.locator('[data-exercise-menu]').click();
  await expect(page.getByRole('menuitem', { name: en.planExAddVideo, exact: true })).toBeVisible();
  expect(calls).toBe(0);
});
