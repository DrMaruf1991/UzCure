import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test, type Page, type Request, type Route } from '@playwright/test';
import { API_GLOB, apiPath, mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

/* HERMETIC (controlled API responses; not live preview proof).
 *
 * Protected plan media must reach the browser's media element as real HTTP
 * range requests. A `<video src>` request carries the session cookie and no
 * other header, so the client first asks the API for a short-lived playback
 * handle through apiFetch (which carries X-Clinic-Slug and the CSRF token);
 * the media element then streams the handle path with Range requests.
 *
 * The fixture never refuses a request: the content route answers 200 with the
 * whole object, exactly as a header-carrying fetch receives it, so every
 * failure below is the client's own behaviour (full-body fetch, blob URL, no
 * Range), not a mocked authorization outcome. The server-side refusal of a
 * header-less read is executed in the engine suites, not mocked here. */
const media = readFileSync(resolve('e2e/fixtures/media/demonstration-160x120.webm'));
const CLINIC = 'synthetic-clinic';
const HANDLE = 'h'.repeat(160);
const PLAYBACK = `/plans/media/playback/${HANDLE}`;

type Seen = { url: string; resourceType: string; method: string; range: string | null; clinic: string | null; csrf: string | null; body: unknown };

function ranged(route: Route) {
  const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
  if (!range) return route.fulfill({ status: 200, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes' }, body: media });
  const start = Number(range[1]);
  const end = range[2] ? Math.min(Number(range[2]), media.length - 1) : media.length - 1;
  return route.fulfill({ status: 206, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${media.length}` }, body: media.subarray(start, end + 1) });
}

async function record(request: Request, seen: Seen[]) {
  const headers = await request.allHeaders();
  let body: unknown = null;
  try { body = request.postDataJSON(); } catch { body = null; }
  seen.push({ url: new URL(request.url()).pathname, resourceType: request.resourceType(), method: request.method(), range: headers.range ?? null, clinic: headers['x-clinic-slug'] ?? null, csrf: headers['x-csrf-token'] ?? null, body });
}

/** Content, playback-handle and inspection endpoints for one asset. */
async function mediaApi(page: Page, asset: string, seen: Seen[], segment?: { start_seconds: number; end_seconds: number }) {
  await page.route(`**/api/plans/jobs/*/media/${asset}/content`, async route => { await record(route.request(), seen); return ranged(route); });
  await page.route(`**/api/plans/jobs/*/media/${asset}/playback`, async route => {
    await record(route.request(), seen);
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ playback_path: PLAYBACK, expires_at: '2099-01-01T00:00:00+00:00', ...(segment ? { segment } : {}) }) });
  });
  await page.route(`**/api${PLAYBACK}`, async route => { await record(route.request(), seen); return ranged(route); });
}

const reads = (seen: Seen[]) => seen.filter(entry => entry.method === 'GET');

function expectRangePlayback(seen: Seen[]) {
  expect(seen.filter(entry => entry.url.endsWith('/content')), 'protected bytes are never downloaded whole by script').toEqual([]);
  const issued = seen.filter(entry => entry.url.endsWith('/playback'));
  expect(issued.length, 'the handle is issued by an authenticated API call').toBeGreaterThan(0);
  for (const entry of issued) {
    expect(entry.method).toBe('POST');
    expect(entry.clinic, 'the issuing request carries the clinic selector').toBe(CLINIC);
  }
  const bytes = reads(seen);
  expect(bytes.length, 'the media element requested the bytes').toBeGreaterThan(0);
  for (const entry of bytes) {
    expect(entry.url).toBe(`/api${PLAYBACK}`);
    expect(entry.resourceType, 'bytes are requested by the media element').toBe('media');
    expect(entry.range, 'every byte request is an HTTP Range request').not.toBeNull();
  }
}

async function openDoctorPlan(page: Page, bound: boolean) {
  const result = workstationResult('short');
  const exercise = (result.phases as Array<{ exercises: Array<Record<string, unknown>> }>)[0].exercises[0];
  const stored = `http://127.0.0.1:8000/api/plans/jobs/${PLAN_JOB}/media/stored-asset/content`;
  Object.assign(exercise, bound
    ? { video_url: stored, has_video: true, video_source: 'doctor_confirmed', media_state: 'available' }
    : { video_url: '', has_video: false, media_state: 'unavailable' });
  const review = syntheticPlanReview(result, { scenario: 'short' });
  review.exercises[0].media = { state: bound ? 'bound' : 'unavailable', status: bound ? 'library_bound' : 'none', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
  await page.addInitScript(slug => { localStorage.setItem('myrehab_lang', 'en'); localStorage.setItem('uzcure.currentClinicSlug', slug); }, CLINIC);
  await mockRehabApi(page, { job: planJob({ result, review }) });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic media reviewer' }) }));
}

test('a stored protected demonstration streams through a playback handle with media-element range requests', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openDoctorPlan(page, true);
  const seen: Seen[] = [];
  await mediaApi(page, 'stored-asset', seen);
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-nav="phases"]').click();
  await page.locator('[data-exercise-row]').first().locator('[data-media-watch]').click();
  const viewer = page.locator('[data-media-viewer]');
  await expect(viewer).toBeVisible();
  const player = viewer.locator('[data-media-viewer-player]');
  await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.readyState).catch(() => 0)).toBeGreaterThanOrEqual(2);
  await expect(player).toHaveAttribute('src', new RegExp(`/api${PLAYBACK}$`));
  expectRangePlayback(seen);
  expect(seen.filter(entry => entry.url.endsWith('/inspect')), 'watching a stored demonstration records no inspection').toEqual([]);
  await page.keyboard.press('Escape');
  await expect(viewer).not.toBeVisible();
});

test('a doctor preview streams by range and records inspection only when the doctor plays it', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openDoctorPlan(page, false);
  const seen: Seen[] = [];
  await mediaApi(page, 'preview-asset', seen);
  const preview = { asset_id: 'preview-asset', preview_token: 'synthetic-preview-token', preview_path: `/plans/jobs/${PLAN_JOB}/media/preview-asset/content`,
    exercise_path: 'phases.0.exercises.0', patient_id: 42, edit_count: 0, content_type: 'video/webm', content_size: media.length, expires_at: '2099-01-01T00:00:00Z' };
  await page.route(`**/api/plans/jobs/${PLAN_JOB}/media/preview`, route => route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(preview) }));
  await page.route(`**/api/plans/jobs/${PLAN_JOB}/media/preview-asset/inspect`, async route => {
    await record(route.request(), seen);
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, asset_id: 'preview-asset', exercise_path: 'phases.0.exercises.0', edit_count: 0, previewed_at: '2026-10-08T12:00:00+00:00' }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-nav="phases"]').click();
  const row = page.locator('[data-exercise-row]').first();
  await row.locator('[data-media-add]').click();
  await row.locator('[data-media-url-input]').fill('https://media.example.invalid/doctor-choice.webm');
  await row.getByRole('button', { name: 'Preview', exact: true }).click();
  const viewer = page.locator('[data-media-viewer]');
  const player = viewer.locator('[data-media-viewer-player]');
  await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.readyState).catch(() => 0)).toBeGreaterThanOrEqual(2);
  expectRangePlayback(seen);
  expect(seen.filter(entry => entry.url.endsWith('/inspect')), 'decoding alone is not the doctor inspecting the video').toEqual([]);
  await viewer.locator('[data-media-play]').click();
  await expect.poll(() => seen.filter(entry => entry.url.endsWith('/inspect')).length).toBe(1);
  const inspection = seen.find(entry => entry.url.endsWith('/inspect'))!;
  expect(inspection.method).toBe('POST');
  expect(inspection.clinic).toBe(CLINIC);
  expect(inspection.body).toEqual({ preview_token: 'synthetic-preview-token', exercise_path: 'phases.0.exercises.0', expected_patient_id: 42, expected_edit_count: 0 });
  await page.keyboard.press('Escape');
  await expect(row.getByRole('button', { name: 'Use this demonstration', exact: true })).toBeEnabled();
});

for (const segmented of [false, true]) test(`the patient plan plays a protected demonstration through a playback handle by range${segmented ? ' with its persisted segment' : ''}`, async ({ page }) => {
  const stored = `http://127.0.0.1:8000/api/plans/jobs/${PLAN_JOB}/media/patient-asset/content`;
  await page.addInitScript(slug => { localStorage.setItem('myrehab_lang', 'en'); localStorage.setItem('uzcure.currentClinicSlug', slug); }, CLINIC);
  const seen: Seen[] = [];
  await page.route(API_GLOB, async route => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json({ role: 'patient', user_id: 5, display_name: 'Synthetic patient', current_clinic_slug: CLINIC, workspace_read_only: false });
    if (path === '/plans/my/current') {
      return json({ status: 'delivered', plan: { plan_id: 91, condition_name: 'Synthetic plan', status: 'delivered', current_phase_number: 1, total_phases: 1,
        phases: [{ phase_number: 1, phase_name: 'Synthetic phase' }],
        exercises: [{ name: 'Synthetic exercise', sets: 1, reps: 1, video_url: stored }] } });
    }
    return json({}, 404);
  });
  // Registered later, so these take precedence over the catch-all above.
  await mediaApi(page, 'patient-asset', seen, segmented ? { start_seconds: 0.2, end_seconds: 0.7 } : undefined);
  await page.goto('/dashboard/patient-plan');
  const view = page.getByTestId('patient-plan');
  await expect(view).toHaveAttribute('data-plan-id', '91', { timeout: 60_000 });
  const header = view.locator('button[aria-controls="pt-plan-ex-0"]');
  if (await header.getAttribute('aria-expanded') !== 'true') await header.click();
  await expect(header).toHaveAttribute('aria-expanded', 'true');
  await expect(view.locator('video[src$="/content"]'), 'a protected demonstration is never a bare header-less <video src>').toHaveCount(0);
  const watch = view.getByRole('button', { name: 'Watch demonstration: Synthetic exercise' });
  await expect(watch, 'the patient asks for the demonstration through a playback handle').toBeVisible();
  await watch.click();
  const player = view.locator('[data-protected-video-player]');
  await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.readyState).catch(() => 0)).toBeGreaterThanOrEqual(2);
  await expect(player).toHaveAttribute('src', new RegExp(`/api${PLAYBACK}$`));
  expectRangePlayback(seen);
  if (segmented) await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.paused && node.currentTime >= 0.69 && node.currentTime <= 0.71)).toBe(true);
});
