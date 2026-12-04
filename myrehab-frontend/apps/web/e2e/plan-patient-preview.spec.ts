/* THE DOCTOR SEES WHAT THE PATIENT WILL RECEIVE (2026-09-26).
 * "Patient view" opens the server's preview (GET /plans/jobs/{id}/patient-preview,
 * built with the mapping approval writes the patient's rows with). It is read-only:
 * opening it sends nothing. */
import { expect, test } from '@playwright/test';

import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const PREVIEW = {
  phase: { phase_number: 1, phase_name: 'Standing and safe transfers', goal: 'Stand safely for two minutes', is_current: true },
  later_phases: 2,
  exercises: [
    { exercise_name: 'Sit-to-stand from a raised chair', sets: 3, reps: 8, frequency: '3 days a week', video_url: 'https://media.example/a.mp4', exercise_description: 'Stand up slowly', precautions: 'Dizziness or knee pain', rest_seconds: 47, days_per_week: 3, laterality: 'Recorded side', assistance_level: 'Recorded assistance', monitoring: 'Recorded monitoring', regression: 'Recorded regression', stop_if_pain_exceeds: 0 },
    { exercise_name: 'Weight shift in standing', duration_minutes: 5, frequency: 'Every day', video_url: null, exercise_description: '', precautions: null },
  ],
  short_term_goals: ['Stand safely'],
  long_term_goals: ['Walk outdoors without a cane'],
  diet: { additional_recommendations: ['Salt below 5 g a day'] },
  medications: [
    { medication: 'Aspirin', dose: '100 mg', state: 'already_in_record' },
    { medication: 'Metformin', dose: '1000 mg', state: 'pending_reconciliation' },
  ],
  medications_shown_to_patient: false,
};

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`the patient view shows what approval would deliver, read-only (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
    await mockRehabApi(page, { job: planJob() });
    let requested = 0;
    await page.route('**/plans/jobs/*/patient-preview', async (route) => {
      requested += 1;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(PREVIEW) });
    });
    const writes: string[] = [];
    page.on('request', (r) => { if (!['GET', 'HEAD', 'OPTIONS'].includes(r.method())) writes.push(r.url()); });
    await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    await page.locator('[data-patient-preview-open]').click();
    const dialog = page.locator('[data-patient-preview]');
    await expect(dialog).toBeVisible();
    await expect(dialog.locator('[data-preview="phase"]')).toContainText('Standing and safe transfers');
    await expect(dialog.locator('[data-preview-card]')).toHaveCount(2);
    await expect(dialog.locator('[data-preview-dose]').first()).toContainText('47');
    for (const field of ['laterality', 'assistance_level', 'monitoring', 'regression', 'stop_if_pain_exceeds']) {
      await expect(dialog.locator(`[data-preview-field="${field}"]`)).toBeVisible();
    }
    await expect(dialog.locator('[data-preview-field="stop_if_pain_exceeds"]')).toContainText('0/10');
    await expect(dialog.locator('[data-preview-video="on"]')).toHaveCount(1);
    // The patient's plan carries no stop criteria, emergency action or home monitoring (removed 2026-10-01).
    await expect(dialog.locator('[data-preview="safety"], [data-preview="monitoring"]')).toHaveCount(0);
    await expect(dialog.locator('[data-med-state="pending_reconciliation"]')).toContainText('Metformin');
    await expect(dialog.locator('[data-med-state="already_in_record"]')).toContainText('Aspirin');
    await expect(dialog.locator('[data-preview="goals"]')).toContainText('Walk outdoors without a cane');
    expect(requested).toBe(1);
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    expect(writes, 'the preview never writes').toEqual([]);
  });
}
