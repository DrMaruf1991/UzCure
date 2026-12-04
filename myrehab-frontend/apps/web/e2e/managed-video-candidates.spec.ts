import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';
import { MANAGED_VIDEO_COPY } from '../src/lib/managed-video-copy';

const media = readFileSync('e2e/fixtures/media/demonstration-160x120.webm');
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`managed library candidate preserves source identity and segment ${language}`, async ({ page }) => {
    const result = workstationResult('short');
    const review = syntheticPlanReview(result, { scenario: 'short' });
    review.exercises[0].media = { state: 'unavailable', status: 'none', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
    const path = 'phases.0.exercises.0';
    const candidateId = 'a'.repeat(64);
    const endpoint = `/plans/jobs/${PLAN_JOB}/media/candidates/${candidateId}/preview`;
    const candidate = { candidate_id: candidateId, association_id: 7, asset_id: 'source-asset', content_sha256: 'b'.repeat(64),
      content_type: 'video/webm', source_registry_id: 'SOURCE', source_exercise_version: 2,
      association: 'reviewed_for_namesake_exercise', review_state: 'approved', segment: { start_seconds: 0.2, end_seconds: 0.7 },
      preview_endpoint: endpoint, state: 'QUARANTINED', clinical_review_state: 'UNREVIEWED_FOR_THIS_EXERCISE', target_match: 'doctor_confirmation_required' };
    const pending = { ...candidate, candidate_id: 'c'.repeat(64), association_id: 8,
      association: 'pending_review_for_this_exercise', review_state: 'pending',
      preview_endpoint: `/plans/jobs/${PLAN_JOB}/media/candidates/${'c'.repeat(64)}/preview` };
    const contentPath = `/plans/jobs/${PLAN_JOB}/media/plan-preview/content`;
    const playbackPath = `/plans/media/playback/${'h'.repeat(160)}`;
    const writes: { path: string; body: unknown }[] = [];
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job: planJob({ result, review }) });
    await page.route(`**/api${playbackPath}`, route => {
      const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
      if (!range) return route.fulfill({ status: 200, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes' }, body: media });
      const start = Number(range[1]);
      const end = range[2] ? Math.min(Number(range[2]), media.length - 1) : media.length - 1;
      return route.fulfill({ status: 206, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${media.length}` }, body: media.subarray(start, end + 1) });
    });
    await page.route('**/api/plans/jobs/**/media/**', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.pathname.endsWith('/candidates')) return route.fulfill({ json: {
        exercise_path: path, patient_id: 42, edit_count: 0, master_revision: null,
        registry_id: 'TARGET', state: 'CANDIDATES_AVAILABLE', candidates: [candidate, pending],
      } });
      if (url.pathname.endsWith('/playback')) return route.fulfill({ json: { playback_path: playbackPath, segment: candidate.segment } });
      writes.push({ path: url.pathname, body: request.postDataJSON() });
      if (url.pathname === `/api${endpoint}`) return route.fulfill({ json: {
        asset_id: 'plan-preview', preview_token: 'synthetic-preview', preview_path: contentPath,
        exercise_path: path, patient_id: 42, edit_count: 0, content_type: 'video/webm', content_size: media.length,
        expires_at: '2099-01-01T00:00:00Z', segment: candidate.segment,
        registry_candidate: { candidate_id: candidateId, association_id: 7, source_registry_id: 'SOURCE', source_exercise_version: 2,
          asset_id: 'source-asset', content_sha256: candidate.content_sha256, review_state: 'approved', target_match: 'doctor_confirmation_required' },
      } });
      if (url.pathname.endsWith('/inspect')) return route.fulfill({ json: { asset_id: 'plan-preview', exercise_path: path, edit_count: 0, previewed_at: '2026-10-13T00:00:00Z' } });
      return route.fulfill({ status: 500, body: '{}' });
    });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-plan-nav="phases"]').click();
    const row = page.locator('[data-exercise-row]').first();
    expect(writes).toEqual([]);
    await row.locator('[data-media-add]').click();
    await row.locator('[data-media-discover]').click();
    await expect(row.locator('[data-media-candidate]')).toHaveCount(2);
    await expect(row.locator('[data-media-candidate-list]')).toContainText(MANAGED_VIDEO_COPY[language].other);
    await expect(row.locator(`[data-media-candidate="${pending.candidate_id}"] [data-media-candidate-preview]`)).toBeDisabled();
    await row.locator(`[data-media-candidate="${candidateId}"] [data-media-candidate-preview]`).click();
    const viewer = page.locator('[data-media-viewer]');
    await expect(viewer).toBeVisible();
    await expect(viewer.locator('[data-media-play]')).toBeEnabled();
    expect(writes).toEqual([{ path: `/api${endpoint}`, body: { exercise_path: path, expected_patient_id: 42, expected_edit_count: 0, expected_master_revision: null } }]);
    const player = viewer.locator('[data-media-viewer-player]');
    await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.currentTime)).toBeGreaterThanOrEqual(0.19);
    await viewer.locator('[data-media-play]').click();
    await expect.poll(() => writes.some(write => write.path.endsWith('/inspect'))).toBe(true);
    await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.paused && node.currentTime >= 0.69 && node.currentTime <= 0.71)).toBe(true);
    expect(writes.some(write => write.path.endsWith('/confirm')), 'playback never confirms the exercise match').toBe(false);
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-media-managed-selection]')).toBeVisible();
    await expect(page.locator('[data-media-rights]')).toHaveCount(0);
    await expect(page.locator('[data-media-expand]')).toBeFocused();
  });
}
