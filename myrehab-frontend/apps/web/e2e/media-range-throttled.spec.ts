import { readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

/* HERMETIC, LOW BANDWIDTH (directive P5). The playback handle's bytes come from
 * a real local HTTP range server on this build's API origin, through Chrome's
 * network stack, throttled with CDP to a slow mobile-class connection; only the
 * JSON API is fulfilled by route interception. Proves range playback and the
 * viewer under latency and low throughput. The 1.6 KB fixture cannot measure
 * time-to-first-frame on large objects; that remains a live measurement. */
const media = readFileSync(resolve('e2e/fixtures/media/demonstration-160x120.webm'));
const PLAYBACK = `/plans/media/playback/${'t'.repeat(160)}`;

test('a protected demonstration plays by range over a throttled connection', async ({ page }) => {
  test.setTimeout(120_000);
  const api = new URL(process.env.NEXT_PUBLIC_API_BASE_URL ?? '');
  const served: Array<{ range: string | null; status: number }> = [];
  const server: Server = createServer((request, response) => {
    if (request.url !== `/api${PLAYBACK}` || request.method !== 'GET') { response.writeHead(404); response.end(); return; }
    const match = request.headers.range?.match(/^bytes=(\d+)-(\d*)$/);
    if (!match) {
      served.push({ range: null, status: 200 });
      response.writeHead(200, { 'Content-Type': 'video/webm', 'Accept-Ranges': 'bytes', 'Content-Length': String(media.length) });
      response.end(media);
      return;
    }
    const start = Number(match[1]);
    const end = match[2] ? Math.min(Number(match[2]), media.length - 1) : media.length - 1;
    served.push({ range: request.headers.range ?? null, status: 206 });
    response.writeHead(206, { 'Content-Type': 'video/webm', 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${media.length}`, 'Content-Length': String(end - start + 1) });
    response.end(media.subarray(start, end + 1));
  });
  await new Promise<void>((done, fail) => { server.once('error', fail); server.listen(Number(api.port), api.hostname, () => done()); });
  try {
    const result = workstationResult('short');
    const exercise = (result.phases as Array<{ exercises: Array<Record<string, unknown>> }>)[0].exercises[0];
    Object.assign(exercise, { video_url: `${api.origin}/api/plans/jobs/${PLAN_JOB}/media/stored-asset/content`, has_video: true, video_source: 'doctor_confirmed', media_state: 'available' });
    const review = syntheticPlanReview(result, { scenario: 'short' });
    review.exercises[0].media = { state: 'bound', status: 'library_bound', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
    await mockRehabApi(page, { job: planJob({ result, review }) });
    await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic media reviewer' }) }));
    await page.route('**/api/plans/jobs/*/media/stored-asset/playback', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ playback_path: PLAYBACK, expires_at: '2099-01-01T00:00:00+00:00' }) }));
    await page.route(`**/api${PLAYBACK}`, route => route.continue()); // to the real throttled network
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-plan-nav="phases"]').click();
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 400, downloadThroughput: 32 * 1024, uploadThroughput: 16 * 1024 });
    await page.locator('[data-exercise-row]').first().locator('[data-media-watch]').click();
    const viewer = page.locator('[data-media-viewer]');
    const player = viewer.locator('[data-media-viewer-player]');
    await expect(player).toHaveAttribute('src', new RegExp(`/api${PLAYBACK}$`));
    await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.readyState), { timeout: 60_000 }).toBeGreaterThanOrEqual(2);
    expect(served.length, 'bytes crossed the throttled network').toBeGreaterThan(0);
    expect(served.every(entry => entry.range !== null && entry.status === 206), JSON.stringify(served)).toBe(true);
    await viewer.locator('[data-media-play]').click();
    await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.currentTime), { timeout: 30_000 }).toBeGreaterThan(0);
    await page.keyboard.press('Escape');
    await expect(viewer).not.toBeVisible();
  } finally {
    await new Promise<void>(done => server.close(() => done()));
  }
});
