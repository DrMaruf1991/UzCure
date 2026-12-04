/* A held candidate-pipeline run, with the phase history the server now returns.
 *
 * Production 2026-09-05, backend 09a5af0: the status route began returning
 * the candidate pipeline's own `progress_phases` (assess done, author done,
 * verify stopped) for job cedd73ec. The live Chrome probe then rendered that
 * held job as `live` instead of `clinical_review_required`, and the swap was
 * rolled back. This is that payload shape, replayed, so the regression is
 * reproduced here first and can never return unseen.
 */
import { expect, test } from '@playwright/test';

import { RUN_JOB, heldJob, mockRehabApi } from './fixtures/rehab-generation';
import { countOf, progression, rowStates } from './support/progression';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const CANDIDATE_HISTORY = [
  { id: 'assess_patient_context', index: 0, label_key: 'generation.phase.assess_patient_context', label_default: 'assess patient context', state: 'done', physical_calls: 1 },
  { id: 'author_grounded_rehabilitation_plan', index: 1, label_key: 'generation.phase.author_grounded_rehabilitation_plan', label_default: 'author grounded rehabilitation plan', state: 'done', physical_calls: 1 },
  { id: 'verify_complete_artifact', index: 2, label_key: 'generation.phase.verify_complete_artifact', label_default: 'verify complete artifact', state: 'stopped', physical_calls: 1 },
];

test('a held run that carries server phase history is still stated as held', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = { ...heldJob(), progress_step: 'clinical_context_review', phases: CANDIDATE_HISTORY };
  await mockRehabApi(page, { job });
  await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
  const stage = page.locator('[data-screen="progress"]');
  await stage.waitFor({ state: 'visible', timeout: 60_000 });
  await expect(stage).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 20_000 });
  await expect(stage).toHaveAttribute('data-progression-origin', 'server_phases');
  // the phases are the server's: two done, the verifying phase stopped there (blocked), 2/3
  const condition = await progression(page);
  expect(condition.state).toBe('settled');
  expect(condition.rows.of).toBe('phases');
  expect(rowStates(condition)).toBe('done,done,blocked');
  expect(countOf(condition)).toBe('2/3');
  await expect(stage.locator('[data-dial-count]')).toHaveText('2/3');
  // the count is the server's own, so it is not qualified as read from the current step
  // the outcome panel still leads with the held state and its reason
  await expect(stage.locator('[data-progression-outcome="clinical_review_required"]')).toBeVisible();
});
