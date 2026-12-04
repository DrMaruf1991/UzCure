/** Real isolated API reads: no response mocking, no generation or clinical
 * writes. Requires a synthetic local job and locally exported storageState.
 * This lane establishes UI/API projection, not provider generation quality. */
import { readFile } from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { readPlanReview } from '../src/lib/plan-review-contract';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
import { isLoopbackAddress, requireApiBase } from './support/production-barrier';

const jobId = process.env.UZCURE_PREVIEW_JOB_ID;
const storageState = process.env.UZCURE_PREVIEW_STORAGE_STATE;
const stored = storageState ? JSON.parse(readFileSync(storageState, 'utf8')) : null;
const clinicSlug = stored?.origins?.find((origin: { origin: string }) => origin.origin === process.env.PLAYWRIGHT_BASE_URL)?.localStorage?.find((entry: { name: string }) => entry.name === 'uzcure.currentClinicSlug')?.value;
const api = requireApiBase();
if (!isLoopbackAddress(new URL(api).hostname)) throw new Error('Real preview review tests require a loopback API.');
test.use({ storageState: storageState || undefined });
test.skip(!jobId || !storageState, 'Provision a synthetic local job and UZCURE_PREVIEW_STORAGE_STATE first.');

for (const [locale, copy] of Object.entries({ en, ru, uz, 'uz-Cyrl': cyrl })) for (const width of [768, 1280]) {
  test(`real local API review/export ${locale} ${width}`, async ({ page }, testInfo) => {
    const response = await page.request.get(`${api}/plans/jobs/${encodeURIComponent(jobId!)}`, { headers: clinicSlug ? { 'X-Clinic-Slug': clinicSlug } : {} });
    expect(response.status()).toBe(200);
    const job = await response.json();
    expect(job.status).toBe('succeeded');
    const parsed = readPlanReview(job);
    expect(parsed.available).toBe(true);
    if (!parsed.available) throw new Error('The real API did not supply a valid revision-bound review.');
    const review = parsed.review;
    const writes: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const request = route.request();
      if (!isLoopbackAddress(new URL(request.url()).hostname)) return route.abort();
      if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) { writes.push(`${request.method()} ${new URL(request.url()).pathname}`); return route.abort(); }
      return route.continue();
    });
    await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`/dashboard/composer?job_id=${encodeURIComponent(jobId!)}`);
    const workspace = page.getByTestId('plan-workspace');
    await expect(workspace).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', locale);
    const queue = page.locator('[data-plan-review-queue]');
    await expect(queue).toHaveAttribute('data-review-revision', String(job.edit_count));
    await expect(queue.locator('[data-review-total]')).toHaveAttribute('data-review-total', String(review.counts.total));
    expect(await queue.locator('[data-review-task]').evaluateAll(rows => rows.map(row => row.getAttribute('data-review-task')))).toEqual(review.decision_queue.map(task => task.id));
    const saveCopy = workspace.getByRole('button', { name: copy.planSaveCopy, exact: true, includeHidden: true });
    const downloadEvent = page.waitForEvent('download');
    await saveCopy.click();
    const downloaded = JSON.parse(await readFile((await (await downloadEvent).path())!, 'utf8'));
    expect(downloaded.schema_version).toBe('uzcure-plan-copy/1.0.0');
    expect(downloaded.job_id).toBe(job.job_id); expect(downloaded.revision).toBe(job.edit_count);
    expect(downloaded.approval_status).toBe('not_approved');
    expect(downloaded.clinical_language).toBe(job.output_language === 'uz-cyrl' ? 'uz-Cyrl' : job.output_language ?? null);
    expect(downloaded.plan.__meta).toBeUndefined();
    expect(downloaded.plan.safety_alerts).toEqual(job.result.safety_alerts);
    expect(downloaded.plan.phases).toEqual(job.result.phases);
    await page.locator('[data-plan-review-rail] [data-plan-nav="phases"]').click();
    const exerciseEdit = page.locator('[data-exercise-edit]').first();
    await expect(exerciseEdit).toBeEnabled();
    await exerciseEdit.click();
    await expect(saveCopy).toBeDisabled();
    await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
    const bar = page.locator('[data-plan-decision-bar]');
    expect((await bar.boundingBox())!.height).toBeLessThanOrEqual(844 * 0.45 + 1);
    expect(writes).toEqual([]); expect(errors).toEqual([]);
    await testInfo.attach('real-local-review', { body: await page.screenshot({ fullPage: false }), contentType: 'image/png' });
  });
}
