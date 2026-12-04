/* A patient-label line the server cannot split is resolved before anything is
 * sent (backend domain/patient_label_ambiguity.py). Admission refuses with the
 * source, line and a key bound to each line's exact text; the composer names
 * the lines in the doctor's language and offers two explicit decisions: the
 * lines hold no name or identifier and are sent as written, or generation
 * proceeds without them. The keys are the server's; the screen never builds
 * one. Synthetic cases only. */
import { expect, test } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord } from './fixtures/job-records';
import { localeBundle } from './support/progression';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const CASE = 'Patient: 64-year-old man, taking Apixaban 5 mg twice daily.\nSynthetic case: subacute knee pain after a fall, walks 200 m with a stick, goal: return to stairs at home independently, no red flags reported.';
const KEYS = ['case_history#1#0123456789abcdef0123', 'document:12#4#fedcba9876543210fedc'];
const REFUSAL = {
  success: false,
  error: {
    code: 'PATIENT_LABEL_AMBIGUOUS',
    message: 'PATIENT_LABEL_AMBIGUOUS: 2 line(s) begin with a patient label',
    details: [
      { source_id: 'case_history', line: 1, key: KEYS[0] },
      { source_id: 'document:12', line: 4, key: KEYS[1] },
    ],
  },
};

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  for (const decision of ['release', 'withhold'] as const) {
    test(`an ambiguous patient-label line needs an explicit ${decision} decision (${lang})`, async ({ page }) => {
      const copy = localeBundle(lang);
      const job = jobRecord('queued');
      const posts: Array<Record<string, unknown>> = [];
      await serveJobRecord(page, job, async (route, path, method) => {
        if (path !== '/plans/jobs' || method !== 'POST') return false;
        const body = route.request().postDataJSON() as Record<string, unknown>;
        posts.push(body);
        if (!body.withhold_ambiguous_label_lines && !body.release_ambiguous_label_lines) {
          await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify(REFUSAL) });
        } else {
          await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ job_id: job.job_id, status: 'queued' }) });
        }
        return true;
      }, lang);
      // The screen states its own language; assert it before reading any copy.
      await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
      await expect(page.locator('html')).toHaveAttribute('lang', lang);
      await page.locator('#composer-history').fill(CASE);
      await page.locator('button[type=submit][form="composer-form"]').click();

      await expect(page.locator('#composer-message')).toContainText(copy['refusal.PATIENT_LABEL_AMBIGUOUS']);
      await expect(page.locator('#composer-message')).not.toContainText('PATIENT_LABEL_AMBIGUOUS:');
      const lines = page.locator('[data-label-lines]');
      await expect(lines.locator('[data-label-line]')).toHaveCount(2);
      await expect(lines.locator('[data-label-line="case_history#1"]')).toHaveText(copy.composerLabelLineCase.replace('{line}', '1'));
      await expect(lines.locator('[data-label-line="document:12#4"]')).toHaveText(copy.composerLabelLineDocument.replace('{line}', '4'));
      await expect(lines.locator('[data-label-lines-release]')).toHaveText(copy.composerLabelLinesRelease);
      await expect(lines.locator('[data-label-lines-withhold]')).toHaveText(copy.composerLabelLinesWithhold);
      // Nothing of the line's text is repeated by this control.
      await expect(lines).not.toContainText('Apixaban');
      expect(posts).toHaveLength(1);
      expect(posts[0].withhold_ambiguous_label_lines).toBeUndefined();
      expect(posts[0].release_ambiguous_label_lines).toBeUndefined();

      await lines.locator(decision === 'release' ? '[data-label-lines-release]' : '[data-label-lines-withhold]').click();
      await expect(page).toHaveURL(new RegExp(`job_id=${job.job_id}`));
      expect(posts).toHaveLength(2);
      // Exactly the server's keys, under exactly one decision; the text is unchanged.
      expect(posts[1][`${decision}_ambiguous_label_lines`]).toEqual(KEYS);
      expect(posts[1][`${decision === 'release' ? 'withhold' : 'release'}_ambiguous_label_lines`]).toBeUndefined();
      expect(posts[1].case_history_text).toBe(CASE);
    });
  }
}

test('editing the case clears a stale decision offer', async ({ page }) => {
  await serveJobRecord(page, jobRecord('queued'), async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify(REFUSAL) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page.locator('[data-label-lines]')).toBeVisible();
  await page.locator('#composer-history').fill(CASE.replace('Apixaban 5 mg', 'Apixaban 2.5 mg'));
  await expect(page.locator('[data-label-lines]')).toHaveCount(0);
});

test('a refusal whose details carry no bound key offers no decision', async ({ page }) => {
  const unbound = { ...REFUSAL, error: { ...REFUSAL.error, details: [{ source_id: 'case_history', line: 1 }] } };
  await serveJobRecord(page, jobRecord('queued'), async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify(unbound) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill(CASE);
  await page.locator('button[type=submit][form="composer-form"]').click();
  await expect(page.locator('#composer-message')).toContainText(localeBundle('en')['refusal.PATIENT_LABEL_AMBIGUOUS']);
  await expect(page.locator('[data-label-lines]')).toHaveCount(0);
});
