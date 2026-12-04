import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

test('doctor addition sends the canonical selection separately from clinical draft content', async ({ page }) => {
  const job = planJob();
  await mockRehabApi(page, { job });
  await page.route('**/exercises/library?*', route => route.fulfill({ json: {
    total: 1, exercises: [{ exercise_id: 'RESP_DIAPHRAGM_001',
      display_name: { en: 'Canonical breathing exercise' }, approval_status: 'approved',
      has_video: false, video_status: 'unavailable' }],
  } }));
  let submitted: { registry_selections: Record<string, string>; edited_result: {
    phases: Array<{ exercises: Array<{ sets?: number; video_url?: string; exercise_id?: string }> }>;
  } } | undefined;
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, async route => {
    submitted = route.request().postDataJSON();
    await route.fulfill({ status: 409, json: { detail: 'This draft changed. Reload before editing.' } });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
  await page.locator('[data-plan-nav-strip]:visible').getByRole('button', { name: /phases/i }).click();
  /* The phases section: its toolbar (+ Add | Edit | Delete, 9134b069) sits in
     the header row; Add opens the add form at the top of the section, set to
     an exercise, whose submit is "Add exercise". */
  const actions = page.locator('#phases');
  await actions.locator('[data-phase-actions-toolbar]').getByRole('button', { name: 'Add', exact: true }).click();
  await expect(actions.locator('[data-phase-add-form="exercise"]')).toBeVisible();
  /* The registry candidate the doctor selects, by name, in the registry
     picker's own list ([data-registry-picker]); the form's add-what chooser
     (Exercise / New phase) is a different set of radios. */
  const candidate = actions.locator('[data-registry-picker]').getByRole('radio', { name: /Canonical breathing exercise/ });
  await expect(candidate).toHaveCount(1);
  await candidate.check();
  /* The add form states the chosen exercise's media state on its registry
     result (data-candidate-media); an existing exercise row further down the
     section states its own media state in the same words. */
  const mediaState = actions.locator('[data-registry-picker] [data-registry-candidate="RESP_DIAPHRAGM_001"] [data-candidate-media="unavailable"]');
  await expect(mediaState).toHaveCount(1);
  await expect(mediaState).toContainText('No internal video available');
  await actions.locator('input[name="sets"]').fill('2');
  await actions.locator('[data-phase-add-form]').getByRole('button', { name: 'Add exercise', exact: true }).click();
  await expect.poll(() => submitted).toBeTruthy();
  const selections = submitted!.registry_selections;
  expect(Object.values(selections)).toEqual(['RESP_DIAPHRAGM_001']);
  const added = submitted!.edited_result.phases[0].exercises.at(-1);
  expect(added?.sets).toBe(2);
  expect(added?.video_url).toBe('');
  expect(added?.exercise_id).toBeUndefined();
  // A concurrent edit must preserve the doctor's form instead of claiming success.
  await expect(actions.locator('input[name="sets"]')).toHaveValue('2');
  await expect(candidate).toBeChecked();
});
