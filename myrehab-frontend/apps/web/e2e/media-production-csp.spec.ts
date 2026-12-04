import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test, type Page, type Route } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

/* HERMETIC replay of the PRODUCTION Content-Security-Policy (release blocker).
 *
 * Production serves the web app from uzcure.com and the API from
 * api.uzcure.com with the policy in public/static-export.config.json, which is
 * byte-identical to host deploy/hetzner/nginx/sites/10-prod.conf:12 (checked
 * when this test was written). Its connect-src names https://api.uzcure.com but
 * its media-src does not, so a media element streaming a playback handle from
 * the API origin is blocked there, while preview sends no CSP and cannot see it.
 *
 * This replays that policy on the composer document with api.uzcure.com mapped
 * to this build's API origin (a different origin from the page, as in
 * production). It FAILS until media-src admits the API origin; the second test
 * proves that exact directive change is sufficient. */
const media = readFileSync(resolve('e2e/fixtures/media/demonstration-160x120.webm'));
const PRODUCTION_API = 'https://api.uzcure.com';
const PLAYBACK = `/plans/media/playback/${'q'.repeat(160)}`;
const productionPolicy = (): string => JSON.parse(readFileSync(resolve('public/static-export.config.json'), 'utf8')).globalHeaders['Content-Security-Policy'];
const apiOrigin = (): string => new URL(process.env.NEXT_PUBLIC_API_BASE_URL ?? '').origin;

function ranged(route: Route) {
  const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
  if (!range) return route.fulfill({ status: 200, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes' }, body: media });
  const start = Number(range[1]);
  const end = range[2] ? Math.min(Number(range[2]), media.length - 1) : media.length - 1;
  return route.fulfill({ status: 206, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${media.length}` }, body: media.subarray(start, end + 1) });
}

async function playStoredUnder(page: Page, policy: string, baseURL: string | undefined) {
  expect(apiOrigin(), 'the test API must be cross-origin to the page, as in production').not.toBe(new URL(baseURL ?? '').origin);
  const result = workstationResult('short');
  const exercise = (result.phases as Array<{ exercises: Array<Record<string, unknown>> }>)[0].exercises[0];
  Object.assign(exercise, { video_url: `${apiOrigin()}/api/plans/jobs/${PLAN_JOB}/media/stored-asset/content`, has_video: true, video_source: 'doctor_confirmed', media_state: 'available' });
  const review = syntheticPlanReview(result, { scenario: 'short' });
  review.exercises[0].media = { state: 'bound', status: 'library_bound', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
  await page.addInitScript(() => {
    localStorage.setItem('myrehab_lang', 'en');
    (window as unknown as { __violations: string[] }).__violations = [];
    document.addEventListener('securitypolicyviolation', event => (window as unknown as { __violations: string[] }).__violations.push(`${event.effectiveDirective} ${event.blockedURI}`));
  });
  await mockRehabApi(page, { job: planJob({ result, review }) });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic media reviewer' }) }));
  await page.route('**/api/plans/jobs/*/media/stored-asset/playback', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ playback_path: PLAYBACK, expires_at: '2099-01-01T00:00:00+00:00' }) }));
  await page.route(`**/api${PLAYBACK}`, ranged);
  await page.route('**/dashboard/composer**', async route => {
    if (route.request().resourceType() !== 'document') return route.fallback();
    const response = await route.fetch();
    return route.fulfill({ response, headers: { ...response.headers(), 'content-security-policy': policy } });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-nav="phases"]').click();
  await page.locator('[data-exercise-row]').first().locator('[data-media-watch]').click();
  const player = page.locator('[data-media-viewer] [data-media-viewer-player]');
  await expect(player).toHaveAttribute('src', new RegExp(`^${apiOrigin()}/api${PLAYBACK}$`));
  const violations = () => page.evaluate(() => (window as unknown as { __violations: string[] }).__violations.filter(entry => entry.startsWith('media-src')));
  await expect.poll(async () => (await violations()).length > 0 || await player.evaluate((node: HTMLVideoElement) => node.readyState >= 2)).toBe(true);
  return { player, violations };
}

test('the production policy admits protected demonstration playback from the API origin', async ({ page, baseURL }) => {
  const policy = productionPolicy().replaceAll(PRODUCTION_API, apiOrigin());
  const { player, violations } = await playStoredUnder(page, policy, baseURL);
  expect(await violations(), 'production media-src blocks the API origin the handle streams from').toEqual([]);
  expect(await player.evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
});

test('adding the API origin to media-src is the sufficient production change', async ({ page, baseURL }) => {
  const corrected = productionPolicy()
    .replace(/media-src ([^;]*)/, (_, sources: string) => `media-src ${sources} ${PRODUCTION_API}`)
    .replaceAll(PRODUCTION_API, apiOrigin());
  const { player, violations } = await playStoredUnder(page, corrected, baseURL);
  expect(await violations()).toEqual([]);
  expect(await player.evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
});
