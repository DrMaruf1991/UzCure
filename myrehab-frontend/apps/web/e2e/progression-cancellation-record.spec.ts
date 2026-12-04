import { expect, test } from '@playwright/test';
import { RUN_JOB, PATIENT_ID, mockRehabApi } from './fixtures/rehab-generation';
import { countOf, expectProgression, localeBundle, locale, progressScreen, row, words } from './support/progression';
import cancelled from './fixtures/recorded-progress-cancelled.json';

/* The recorded cancellation (job dac284a4, 2026-09-21): accepted while the
   patient assessment stage was running. */
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`cancelled actual record preserves started stage without claiming a retained assessment in ${language}`, async ({ page }) => {
    await page.addInitScript((lang) => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job: { ...cancelled, job_id: RUN_JOB, patient_id: PATIENT_ID } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const strings = localeBundle(language);
    const condition = await expectProgression(page, (c) => c.outcome?.id, 'generation_held');
    // Named as the clinic's own cancellation, not as a safety hold.
    expect(condition.outcome?.cancelled).toBe(true);
    expect(condition.title).toEqual(locale('prog.state.cancelledName'));
    await expect(page.locator('#gen-progress-title')).toHaveText(strings['prog.state.cancelledName']);
    // One stage finished; the started assessment is stated as stopped there, the rest never reached.
    expect(countOf(condition)).toBe('1/10');
    expect(row(condition, 'prepare_case').state).toBe('done');
    expect(row(condition, 'assess_patient_context').state).toBe('blocked');
    expect(row(condition, 'assess_patient_context').stateLabel).toEqual(locale('prog.state.stopped'));
    await expect(progressScreen(page).locator('[data-clinical-stage="assess_patient_context"]')).toContainText(strings['prog.state.stopped']);
    expect(condition.rows.list.slice(2).every((item) => item.state === 'todo' || item.state === 'optional')).toBe(true);
    // The phase it stopped in is named, and no assessment is claimed as retained.
    expect(condition.outcome?.stoppedIn).not.toBeNull();
    await expect(page.locator('[data-progression-outcome]')).toContainText(words(condition.outcome!.stoppedIn!, language));
    await expect(page.locator('[data-progression-detail]')).toContainText(strings['prog.held.noEvidence']);
    await expect(progressScreen(page)).not.toContainText(strings['prog.stoppedUnnamed']);
    await expect(page.getByTestId('plan-workspace')).toHaveCount(0);
  });
}

for (const [contract, seconds] of [['bounded', 1.08], ['legacy', undefined], ['unknown', null]] as const) {
  test(`cancelled clinical phase ends at accepted cancellation despite ${contract} provider timing`, async ({ page }) => {
    await mockRehabApi(page, { job: { ...cancelled, job_id: RUN_JOB, patient_id: PATIENT_ID,
      stage_timeline: [{ stage: 'assess_patient_context', state: 'failed', started_at: '2026-09-21T12:54:17.738643+00:00', ended_at: '2026-09-21T12:54:47.701221+00:00', seconds: 29.95, calls: 1, ...(seconds !== undefined ? { workflow_seconds: seconds } : {}) }],
    } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    /* The stopped stage ran from 12:54:17.717 to the accepted cancellation at
       12:54:18.815: 0:01, never the provider's 29.95 s call. */
    const condition = await expectProgression(page, (c) => c.state, 'settled');
    expect(row(condition, 'assess_patient_context').time).toMatchObject({ kind: 'measured', text: '0:01' });
    await expect(page.locator('[data-clinical-stage="assess_patient_context"] [data-phase-time]')).toHaveText('0:01');
    // The request clock includes the queue and stops at the cancellation.
    expect(condition.elapsed).toEqual({ from: 'created_at', seconds: 1 });
    await expect(page.locator('[data-rg-clock] [data-elapsed]')).toHaveText('0:01');
  });
}
