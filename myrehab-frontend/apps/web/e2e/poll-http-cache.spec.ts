/* The job read through a real HTTP server, in real Chrome. page.route
 * disables the HTTP cache, so this spec serves the API itself: an unchanged
 * job must come back as 304 revalidations, and the CORS preflight that
 * X-Clinic-Slug forces must be reused for Access-Control-Max-Age instead of
 * preceding every read (A-POLL-2: OPTIONS:GET < 5 %).
 *
 * The API origin is baked into the build, so it runs alone:
 *   npm run test:e2e:http-cache   (builds against http://127.0.0.1:8123/api) */
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';

import { expect, test } from '@playwright/test';

import { jobRecord } from './fixtures/job-records';

const api = new URL(process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8000/api');
const APP_ORIGIN = `http://127.0.0.1:${process.env.PLAYWRIGHT_PORT ?? '3100'}`;
const ETAG = 'W/"jr-author-1"';
const job = jobRecord('author-running', { poll_after_ms: 500 });
const seen: Array<{ method: string; path: string; status: number }> = [];
let server: Server;

test.skip(api.port !== '8123', 'needs the fixture-API build: npm run test:e2e:http-cache');

function reply(req: IncomingMessage, res: ServerResponse) {
  const path = new URL(req.url ?? '/', api.origin).pathname.replace(/^\/api/, '');
  const cors = { 'Access-Control-Allow-Origin': APP_ORIGIN, 'Access-Control-Allow-Credentials': 'true', Vary: 'Origin' };
  if (req.method === 'OPTIONS') {
    seen.push({ method: 'OPTIONS', path, status: 204 });
    res.writeHead(204, { ...cors, 'Access-Control-Allow-Methods': 'GET, POST, DELETE', 'Access-Control-Allow-Headers': String(req.headers['access-control-request-headers'] ?? '*'), 'Access-Control-Max-Age': '600' });
    res.end();
    return;
  }
  const json = (status: number, body: unknown, headers: Record<string, string> = {}) => {
    res.writeHead(status, { ...cors, 'Content-Type': 'application/json', ...headers });
    res.end(JSON.stringify(body));
  };
  if (path === '/auth/session-context') return json(200, { role: 'doctor', user_id: 1, display_name: 'Dr Local', current_clinic_slug: 'qa', workspace_read_only: false });
  if (path === '/doctor-patient/my') return json(200, [{ patient_id: 42, name: 'Dilshod Karimov', diagnosis: null }]);
  if (path === `/plans/jobs/${job.job_id}`) {
    if (req.headers['if-none-match'] === ETAG) {
      seen.push({ method: 'GET', path, status: 304 });
      res.writeHead(304, { ...cors, ETag: ETAG, 'Cache-Control': 'private, no-cache' });
      res.end();
      return;
    }
    seen.push({ method: 'GET', path, status: 200 });
    return json(200, job, { ETag: ETAG, 'Cache-Control': 'private, no-cache' });
  }
  return json(404, {});
}

test.beforeAll(async () => {
  server = createServer(reply);
  await new Promise<void>((resolve) => server.listen(Number(api.port), '127.0.0.1', resolve));
});
test.afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
});

test('an unchanged job is revalidated with 304 and preflighted once', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('myrehab_lang', 'en');
    localStorage.setItem('uzcure.currentClinicSlug', 'qa'); // X-Clinic-Slug, as in production
  });
  await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
  await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
  await page.waitForTimeout(4000);
  const reads = seen.filter((r) => r.method === 'GET' && r.path === `/plans/jobs/${job.job_id}`);
  const preflights = seen.filter((r) => r.method === 'OPTIONS' && r.path === `/plans/jobs/${job.job_id}`);
  expect(reads.length, JSON.stringify(seen)).toBeGreaterThanOrEqual(5);
  expect(reads.filter((r) => r.status === 304).length, 'every read after the first is a revalidation').toBe(reads.length - 1);
  expect(preflights.length, 'the preflight is reused for Access-Control-Max-Age').toBeLessThanOrEqual(1);
});
