import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { RUN_JOB, PATIENT_ID, mockRehabApi } from './fixtures/rehab-generation';
import retryRecord from './fixtures/recorded-progress-retry.json';
import capRecord from './fixtures/recorded-progress-cap.json';
import { countOf, expectProgression, locale, localeBundle, row } from './support/progression';

for (const language of ['en', 'uz', 'ru', 'uz-Cyrl']) {
  const strings = JSON.parse(readFileSync(path.join(__dirname, '../src/locales', `${language}.json`), 'utf8'));
  test(`recorded nonretryable cap has a reason in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job: { ...capRecord, job_id: RUN_JOB, patient_id: PATIENT_ID } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome).toContainText(strings['prog.failure.processingLimit']);
    await expect(outcome).not.toContainText(strings['prog.held.reasonUnstated']);
    await expect(page.getByRole('button', { name: strings['prog.action.retry'], exact: true })).toHaveCount(0);
  });
}

test('retry retains completed clinical work without an invented active phase', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: { ...retryRecord, job_id: RUN_JOB, patient_id: PATIENT_ID } });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const en = localeBundle('en');
  const condition = await expectProgression(page, (c) => countOf(c), '3/10');
  // A second attempt replaying recorded work: said so at the dial's centre, never a running stage.
  expect(condition.state).toBe('live');
  expect(condition.resumed).toBe(true);
  expect(condition.centre).toEqual(locale('prog.recovery.resumingRecorded'));
  await expect(page.locator('[data-progression-centre]')).toHaveText(en['prog.recovery.resumingRecorded']);
  expect(condition.rows.list.some((item) => item.state === 'current')).toBe(false);
  // Completed clinical work is kept; the stage the last attempt stopped in says so.
  for (const id of ['prepare_case', 'assess_patient_context', 'check_readiness']) expect(row(condition, id).state).toBe('done');
  expect(row(condition, 'retrieve_evidence').state).toBe('blocked');
  expect(row(condition, 'retrieve_evidence').stateLabel).toEqual(locale('prog.recovery.previousStop'));
  await expect(page.locator('[data-clinical-stage="retrieve_evidence"]')).toContainText(en['prog.recovery.previousStop']);
  // A previous attempt's open stage is not a running clock, and nothing is "happening now".
  expect(row(condition, 'retrieve_evidence').time.kind).not.toBe('running');
  expect(condition.work).toEqual([]);
  await expect(page.locator('[data-layer-work]')).toHaveCount(0);
});
