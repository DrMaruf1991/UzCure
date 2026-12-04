import { expect, test } from '@playwright/test';

import { openStagingPlan, releaseJob, serveStagingPlan } from './support/staging-plan';

/*
 * UI-R2 (frontend half; roots ledger 2026-10-11). A MISSING DOSE FIELD IS AN
 * EMPTY INPUT IN ITS OWN CELL.
 *
 * Staging (web afa8373c) drew each "missing" field as its own list item with
 * a "State" button that opened the whole exercise editor: 12-25 prompts per
 * plan. On the real hip plan as the release engine serves it
 * (plan-review/1.2.0: {value, state, unit}, `missing` only where the schema
 * forbids the blank):
 *   - no per-field "State" button and no second editor open;
 *   - each missing numeric field is an empty input in the row; the row says
 *     once how many fields are still to state; `not_stated_ok` is never asked;
 *   - typing a value and pressing Enter saves that one field through the
 *     existing edit API (POST /plans/jobs/{id}/edit, expected_edit_count),
 *     every other field of the plan unchanged, every exercise's server-stamped
 *     occurrence_id echoed back unchanged (engine V5);
 *   - the row then shows the saved value.
 */
const PATH = 'phases.0.exercises.0';
type Dose = Record<string, { state: string; value?: unknown }>;
type Plan = { phases: Array<{ exercises: Array<Record<string, unknown>> }> };

test('hip (release engine): missing days a week is stated inline and saved, occurrence ids echoed', async ({ page }) => {
  const job = releaseJob('hip');
  const result = job.result as Plan;
  /* Stored jobs predate occurrence stamping: stamp them as the server does for new plans. */
  result.phases.forEach((phase, p) => phase.exercises.forEach((exercise, e) => { exercise.occurrence_id = `ex-${p}${e}abcdef01`; }));
  const exercises = (job.review as { exercises: Array<{ path: string; dose: Dose }> }).exercises;
  const dose = exercises.find((item) => item.path === PATH)!.dose;
  expect(dose.days_per_week.state).toBe('missing');
  const served = await serveStagingPlan(page, job);
  await openStagingPlan(page, job);
  await page.locator('[role="tab"][data-plan-nav="rehab"]').click();
  const row = page.locator(`[data-exercise-path="${PATH}"]`);
  await expect(row).toBeVisible();

  await expect(page.getByRole('button', { name: 'State', exact: true })).toHaveCount(0);
  const missing = Object.entries(dose).filter(([, field]) => field.state === 'missing').map(([name]) => name);
  await expect(row.locator('[data-dose-to-state]')).toHaveAttribute('data-dose-to-state', String(missing.length));
  for (const [name, field] of Object.entries(dose)) {
    if (field.state === 'not_stated_ok') await expect(row.locator(`[data-dose-input="${name}"]`)).toHaveCount(0);
  }
  const input = row.locator('[data-dose-input="days_per_week"]').getByRole('textbox', { name: 'Days a week' });
  await expect(input).toBeVisible();
  await expect(input).toHaveValue('');
  await expect(page.locator('[data-dose-form]')).toHaveCount(0);

  await input.fill('3');
  await input.press('Enter');
  await expect.poll(() => served.edits.length).toBe(1);
  const sent = served.edits[0] as { edited_result: Plan; expected_edit_count: number };
  expect(sent.expected_edit_count).toBe(0);
  const before = result.phases[0].exercises[0];
  const after = sent.edited_result.phases[0].exercises[0];
  expect(after.days_per_week).toBe(3);
  for (const key of Object.keys(before)) if (key !== 'days_per_week' && key !== 'dose_applicability') expect(after[key], `${key} unchanged`).toEqual(before[key]);
  expect(sent.edited_result.phases.flatMap((phase) => phase.exercises.map((exercise) => exercise.occurrence_id)))
    .toEqual(result.phases.flatMap((phase) => phase.exercises.map((exercise) => exercise.occurrence_id)));

  await expect(row.locator('[data-dose-input="days_per_week"]')).toHaveCount(0);
  await expect(row.locator('[data-exercise-frequency]')).toContainText('3');
  await expect(row.locator('[data-dose-to-state]')).toHaveCount(missing.length - 1 ? 1 : 0);
});

test('stroke (release engine): a stated value is the contract cell\'s own value', async ({ page }) => {
  const job = releaseJob('stroke');
  const exercise = ((job.review as { exercises: Array<{ path: string; dose: Dose }> }).exercises).find((item) => item.path === PATH)!;
  const result = job.result as Plan;
  expect(exercise.dose.sets.state).toBe('stated');
  /* A stated value the plan body does not repeat is still drawn from the contract. */
  result.phases[0].exercises[0].sets = null;
  exercise.dose.sets.value = 4;
  await serveStagingPlan(page, job);
  await openStagingPlan(page, job);
  await page.locator('[role="tab"][data-plan-nav="rehab"]').click();
  await expect(page.locator(`[data-exercise-path="${PATH}"] [data-dose-summary]`)).toContainText('4');
});
