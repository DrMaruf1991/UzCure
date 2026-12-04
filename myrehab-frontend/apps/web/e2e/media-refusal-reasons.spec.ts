import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

/* A refused demonstration preview says the server's reason, in the doctor's language.
 *
 * LIVE preview (engine 75fc36e, 2026-10-08, 0 licence grants): POST
 * .../media/preview for a shared-library candidate answers 403 "Current
 * permission for this demonstration is unavailable." The web client mapped
 * every status it did not list (403, 503) to planVideoImportFailed, "This
 * address could not be imported. Use a direct HTTPS MP4 or WebM video up to
 * 20 MB" - a claim about the address that is false for a permission or storage
 * refusal, and an instruction (try another address) that cannot help.
 *
 * The statuses are the engine's MediaBindingError contract
 * (media_service.py / media_permissions.py): 403 permission unavailable,
 * 404 gone, 409 plan or exercise changed, 410 expired, 422 the address could
 * not be imported, 429 capacity, 503 private storage unavailable. Any other
 * status or a network failure is reported without blaming the address. */
const refusals: Array<{ status: number; key: string }> = [
  { status: 403, key: 'planVideoPermissionUnavailable' },
  { status: 503, key: 'planVideoStorageUnavailable' },
  { status: 500, key: 'planVideoPreviewFailed' },
  { status: 422, key: 'planVideoImportFailed' },
];

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const { status, key } of refusals) {
    test(`a ${status} preview refusal states its reason ${language}`, async ({ page }) => {
      const dictionary = JSON.parse(readFileSync(`src/locales/${language}.json`, 'utf8')) as Record<string, string>;
      const result = workstationResult('short');
      const review = syntheticPlanReview(result, { scenario: 'short' });
      review.exercises[0].media = { state: 'unavailable', status: 'none', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
      const exercisePath = 'phases.0.exercises.0';
      const candidate = { candidate_id: 'recorded-candidate', registry_id: 'SYNTHETIC-1', source_url: 'https://media.example.invalid/recorded-candidate.webm', source_registry_id: 'RECORDED-SOURCE', source_name: 'Recorded source exercise', source: 'shared_exercise_library', association: 'unreviewed_maintained_identity', clinical_review_state: 'UNREVIEWED', license_state: 'UNVERIFIED', state: 'QUARANTINED' };
      await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
      await mockRehabApi(page, { job: planJob({ result, review }) });
      await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }) }));
      const writes: string[] = [];
      await page.route('**/api/plans/jobs/**/media/**', async route => {
        const url = new URL(route.request().url());
        if (url.pathname.endsWith('/candidates')) {
          return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ patient_id: 42, edit_count: 0, exercise_path: exercisePath, registry_id: 'SYNTHETIC-1', state: 'CANDIDATES_AVAILABLE', candidates: [candidate] }) });
        }
        writes.push(url.pathname);
        return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code: 'REFUSED', message: 'server reason', details: [] } }) });
      });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      await page.locator('[data-plan-nav="phases"]').click();
      const row = page.locator('[data-exercise-row]').first();
      await row.locator('[data-media-add]').click();
      await row.locator('[data-media-discover]').click();
      await row.locator('[data-media-candidate-preview]').click();
      const shown = page.locator('[data-media-viewer] [data-media-error]');
      await expect(shown).toBeVisible();
      if (key !== 'planVideoImportFailed') await expect(shown, 'a refusal that is not about the address never blames the address').not.toHaveText(dictionary.planVideoImportFailed);
      expect(typeof dictionary[key], `${language} names the ${status} refusal`).toBe('string');
      await expect(shown).toHaveText(dictionary[key]);
      expect(writes).toEqual([`/api/plans/jobs/${PLAN_JOB}/media/preview`]);
      await page.keyboard.press('Escape');
    });
  }
}
