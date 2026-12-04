/* The server's own phase history renders as authoritative (board round 3, D3).
 *
 * progress_steps.phases_reached now returns rows whose ids are the phase
 * vocabulary itself — understanding / constructing / verifying. Round 3 of the
 * board executed the checked-in parser against those rows and got three
 * unplaceable phases and 0/3. This proves the contract end to end in Chrome:
 * origin is server_phases, the count is the server's (no "from the current
 * step" qualifier), and each row carries the state the server stated.
 */
import { expect, test } from '@playwright/test';

import { RUN_JOB, mockRehabApi, runningJob } from './fixtures/rehab-generation';
import { countOf, expectProgression } from './support/progression';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const SERVER_PHASES = [
  { id: 'understanding', label_key: 'generation.phase.understanding', label_default: 'understanding', state: 'done' },
  { id: 'constructing', label_key: 'generation.phase.constructing', label_default: 'constructing', state: 'running' },
  { id: 'verifying', label_key: 'generation.phase.verifying', label_default: 'verifying', state: 'pending' },
];

test('phase rows named by phase id are placed, counted and stated as the server said', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan', { phases: SERVER_PHASES }) });
  await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
  const stage = page.locator('[data-screen="progress"]');
  await stage.waitFor({ state: 'visible', timeout: 60_000 });

  await expect(stage).toHaveAttribute('data-progression-origin', 'server_phases');
  // each row carries the state the server stated, in the screen's own vocabulary
  const condition = await expectProgression(page, (c) => c.rows.list.map((row) => `${row.id}:${row.state}`).join(','), 'understanding:done,constructing:current,verifying:todo');
  expect(condition.state).toBe('live');
  expect(countOf(condition)).toBe('1/3');
  await expect(stage.locator('[data-dial-count]')).toHaveText('1/3');
  // the count is the server's, so it is not qualified as inferred
  // and nothing was left "unplaceable"
  await expect(stage.locator('[data-progression-unplaceable="true"]')).toHaveCount(0);
});

test('a held run whose server history stops in understanding shows 0/3 and a stopped first phase', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const held = {
    ...runningJob('clinical_context_review'),
    status: 'needs_clinician_input',
    liveness: 'terminal',
    verdict: 'insufficient_information',
    is_actionable: false,
    phases: [
      { id: 'understanding', label_key: 'generation.phase.understanding', label_default: 'understanding', state: 'stopped' },
      { id: 'constructing', label_key: 'generation.phase.constructing', label_default: 'constructing', state: 'pending' },
      { id: 'verifying', label_key: 'generation.phase.verifying', label_default: 'verifying', state: 'pending' },
    ],
    result: { artifact_type: 'clinical_context_assessment', interpretation_sufficient: false, required_clinician_inputs: ['Current resting blood pressure.'] },
  };
  await mockRehabApi(page, { job: held });
  await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
  const stage = page.locator('[data-screen="progress"]');
  await expect(stage).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 60_000 });
  await expect(stage).toHaveAttribute('data-progression-origin', 'server_phases');
  // the first phase is where it stopped (blocked); nothing later is shown as reached
  const condition = await expectProgression(page, (c) => c.rows.list.map((row) => `${row.id}:${row.state}`).join(','), 'understanding:blocked,constructing:todo,verifying:todo');
  expect(countOf(condition)).toBe('0/3');
  await expect(stage.locator('[data-dial-count]')).toHaveText('0/3');
});
