import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

import { mockRehabApi, PATIENT_ID } from './fixtures/rehab-generation';

/* R9 GUARD (hermetic, real recorded plan): the screen's self-check names lost
   content by payload path and count only. A unique synthetic clinical string
   is put in a goal's prose that no renderer paints, so the self-check lists
   that path as not on screen; the string must never reach a diagnostic
   attribute or the console (which reports losses once every section is open). */
const SYNTHETIC = 'ZQX-SYNTHETIC-CLINICAL-7f3a warfarin five mg nightly';
const recorded = JSON.parse(readFileSync('e2e/fixtures/recorded-plan-four-languages.json', 'utf8')) as { job_id: string; result: Record<string, unknown> & { goals?: Record<string, unknown>[] } };
const goals = [...(recorded.result.goals ?? [])];
goals[0] = { ...goals[0], unrendered_remark: `${SYNTHETIC} with meals` };
const job = { ...recorded, result: { ...recorded.result, goals }, patient_id: PATIENT_ID };

test('lost-content diagnostics carry paths and counts, never clinical text', async ({ page }) => {
  const consoleText: string[] = [];
  page.on('console', (message) => consoleText.push(message.text()));
  await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'en'));
  await mockRehabApi(page, { job, jobs: [{ job_id: recorded.job_id, patient_id: PATIENT_ID, status: 'succeeded', created_at: '2026-10-07T17:41:56Z' }] });
  await page.goto(`/dashboard/composer?job_id=${recorded.job_id}`);
  const workspace = page.getByTestId('plan-workspace');
  await expect(workspace).toBeVisible({ timeout: 30_000 });
  const diagnostics = async () => `${(await workspace.getAttribute('data-plan-condition')) ?? ''}${(await workspace.getAttribute('data-review-condition')) ?? ''}`;
  const lostPaths = async () => (JSON.parse((await workspace.getAttribute('data-plan-condition')) || '{"lost":[]}').lost as Array<{ path: string }>).map((loss) => loss.path);
  await expect.poll(lostPaths, { timeout: 15_000 }).toContain('goals.0.unrendered_remark');
  expect(await diagnostics()).not.toContain('ZQX-SYNTHETIC');
  await page.locator('[data-expand-all]').click();
  /* Every section open: the console reports the loss, by count and path. */
  await expect.poll(() => consoleText.some((line) => line.includes('[plan-condition]') && line.includes('goals.0.unrendered_remark')), { timeout: 15_000 }).toBe(true);
  expect(await diagnostics()).not.toContain('ZQX-SYNTHETIC');
  const carriers = await page.evaluate((needle) => [...document.querySelectorAll('*')].flatMap((el) => [...el.attributes].filter((a) => a.value.includes(needle)).map((a) => `${el.tagName}[${a.name}]`)), 'ZQX-SYNTHETIC');
  expect(carriers).toEqual([]);
  expect(consoleText.filter((line) => line.includes('ZQX-SYNTHETIC'))).toEqual([]);
});
