import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

const media = readFileSync('e2e/fixtures/media/demonstration-160x120.webm');
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
 for (const source of ['shared', 'commons']) {
  test(`${source} candidates stay unreviewed until deliberate preview ${language}`, async ({ page }) => {
    const result = workstationResult('short');
    const review = syntheticPlanReview(result, { scenario: 'short' });
    review.exercises[0].media = { state: 'unavailable', status: 'none', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
    const job = planJob({ result, review });
    const exercisePath = 'phases.0.exercises.0';
    const candidateUrl = source === 'commons' ? 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.webm' : 'https://media.example.invalid/recorded-candidate.webm';
    const sourcePage = 'https://commons.wikimedia.org/wiki/File:Example.webm';
    const candidate = source === 'commons'
      ? { candidate_id: 'abcdef012345abcdef012345', registry_id: '', source_url: candidateUrl, source_page_url: sourcePage, source_record_id: '123', source_version: null, title: 'Recorded source exercise', source_name: 'Recorded source exercise', source: 'wikimedia_commons', association: 'unreviewed_search_result', mime: 'video/webm', content_sha256: null, request_id: 'test-request', source_rights_format: 'provider_metadata_may_contain_html', source_rights_metadata: { Artist: { value: '<img data-untrusted-rights src=x onerror=alert(1)>' } }, clinical_review_state: 'UNREVIEWED', license_state: 'UNVERIFIED', state: 'QUARANTINED' }
      : { candidate_id: 'recorded-candidate', registry_id: 'SYNTHETIC-1', source_url: candidateUrl, source_registry_id: 'RECORDED-SOURCE', source_name: 'Recorded source exercise', source: 'shared_exercise_library', association: 'unreviewed_maintained_identity', clinical_review_state: 'UNREVIEWED', license_state: 'UNVERIFIED', state: 'QUARANTINED' };
    const contentPath = `/plans/jobs/${PLAN_JOB}/media/candidate-preview/content`;
    const gets: string[] = [], writes: { path: string; body: unknown }[] = [], handles: string[] = [], contentReads: string[] = [];
    const playbackPath = `/plans/media/playback/${'c'.repeat(160)}`;

    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job });
    await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }) }));
    // After mockRehabApi: a later route takes precedence over its catch-all.
    await page.route(`**/api${playbackPath}`, route => route.fulfill({ status: 200, contentType: 'video/webm', body: media }));
    await page.route('**/api/plans/jobs/**/media/**', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.pathname.endsWith('/candidates')) {
        gets.push(url.search);
        expect(Object.fromEntries(url.searchParams)).toEqual({ exercise_path: exercisePath, expected_patient_id: '42', expected_edit_count: '0' });
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ patient_id: 42, edit_count: 0, exercise_path: exercisePath, registry_id: candidate.registry_id, state: 'CANDIDATES_AVAILABLE', candidates: [candidate] }) });
      }
      if (url.pathname.endsWith('/content')) { contentReads.push(url.pathname); return route.fulfill({ status: 200, contentType: 'video/webm', body: media }); }
      // A playback handle is a read grant for the preview, not a plan write.
      if (url.pathname.endsWith('/playback')) { handles.push(url.pathname); return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ playback_path: playbackPath, expires_at: '2099-01-01T00:00:00+00:00' }) }); }
      writes.push({ path: url.pathname, body: request.postDataJSON() });
      if (url.pathname.endsWith('/preview')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ asset_id: 'candidate-preview', preview_token: 'synthetic-preview', preview_path: contentPath, exercise_path: exercisePath, patient_id: 42, edit_count: 0, content_type: 'video/webm', content_size: media.length, expires_at: '2099-01-01T00:00:00Z' }) });
      return route.fulfill({ status: 500, body: '{}' });
    });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-plan-nav="phases"]').click();
    const row = page.locator('[data-exercise-row]').first();
    await row.locator('[data-media-add]').click();
    await expect(row.locator('[data-media-discover]')).toBeVisible();
    expect(gets).toEqual([]); expect(writes).toEqual([]);
    await row.locator('[data-media-discover]').click();
    await expect(row.locator('[data-media-candidate]')).toHaveCount(1);
    await expect(row.locator('[data-media-candidate-list]')).toContainText('Recorded source exercise');
    const dictionary = JSON.parse(readFileSync(`src/locales/${language}.json`, 'utf8'));
    await expect(row.locator('[data-media-candidate-list]')).toContainText(dictionary.planVideoCandidatesUnreviewed);
    if (source === 'commons') {
      await expect(row.locator('[data-media-candidate-source-page]')).toHaveAttribute('href', sourcePage);
      await expect(row.locator('[data-media-candidate-source-page]')).toHaveText(dictionary.planVideoCandidateSourcePage);
      await expect(page.locator('[data-untrusted-rights]')).toHaveCount(0);
    } else await expect(row.locator('[data-media-candidate-source-page]')).toHaveCount(0);
    expect(gets).toHaveLength(1); expect(writes).toEqual([]);
    await row.locator('[data-media-candidate-preview]').click();
    const viewer = page.locator('[data-media-viewer]');
    await expect(viewer).toBeVisible();
    await expect(viewer.locator('[data-media-viewer-player]')).toHaveAttribute('src', new RegExp(`/api${playbackPath}$`));
    await expect.poll(() => viewer.locator('[data-media-viewer-player]').evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
    expect(writes).toEqual([{ path: `/api/plans/jobs/${PLAN_JOB}/media/preview`, body: { source_url: candidateUrl, exercise_path: exercisePath, expected_patient_id: 42, expected_edit_count: 0 } }]);
    expect(handles).toEqual([`/api/plans/jobs/${PLAN_JOB}/media/candidate-preview/playback`]);
    expect(contentReads, 'protected bytes are never fetched whole by script').toEqual([]);
    await page.keyboard.press('Escape');
    await expect(row.locator('[data-media-watch]')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)).toBe(false);
  });
 }
}
