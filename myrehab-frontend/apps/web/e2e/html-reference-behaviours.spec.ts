/* A-FE-9: the useful behaviour of the legacy HTML references, carried over
 * natively. Typed uploads, print (the browser's Save as PDF), "Adapt plan" and
 * the evidence entry are here; save draft is e2e/rehab-input-refresh.spec.ts,
 * and the printed document itself is e2e/home-programme-print.spec.ts. The
 * workspace embeds no HTML: no dangerouslySetInnerHTML in src/components or
 * src/lib except JSON-LD data serialised by lib/json-ld, and no iframe or
 * srcdoc on the plan screen. (src/app/layout.tsx:55 injects a constant theme
 * script before paint. It carries no data and is not part of the plan
 * workspace.) */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

import { expect, test } from '@playwright/test';

import { jsonLdText } from '../src/lib/json-ld';
import { PATIENT_ID, jobRecord, serveJobRecord, type ExtraRoute } from './fixtures/job-records';
import type { JobRecord } from '../src/lib/job-contract';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

declare global {
  interface Window { __printed: number }
}

const KINDS = [
  ['case', 'Upload case history'],
  ['lab', 'Upload lab results'],
  ['imaging', 'Upload imaging report'],
  ['other', 'Upload other documents'],
] as const;

test('each upload says what kind of document it is', async ({ page }) => {
  const kinds: string[] = [];
  await serveJobRecord(page, jobRecord('succeeded'), async (route, path, method) => {
    if (path !== '/plans/upload-document' || method !== 'POST') return false;
    const body = route.request().postDataBuffer()?.toString('latin1') ?? '';
    kinds.push(body.match(/name="document_kind"\r\n\r\n([a-z]+)\r\n/)?.[1] ?? '');
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ document_id: 70 + kinds.length, extracted_text: `Extract ${kinds.length}`, extraction_method: 'text' }) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('[data-screen="input"]').waitFor({ state: 'visible', timeout: 90_000 });
  for (const [kind, label] of KINDS) {
    /* Each kind's input by its own hook; the input is hidden from assistive
       technology, and its button carries the kind's name (`label`). */
    await expect(page.locator(`[data-upload-kind="${kind}"]`)).toHaveAccessibleName(label);
    await page.locator(`[data-upload-input="${kind}"]`).setInputFiles({ name: `${kind}.txt`, mimeType: 'text/plain', buffer: Buffer.from(`${kind} report`) });
    await expect.poll(() => kinds.length).toBe(KINDS.findIndex(([k]) => k === kind) + 1);
  }
  expect(kinds).toEqual(['case', 'lab', 'imaging', 'other']);
  await expect(page.locator('[data-composer-upload-list] [data-upload-item][data-state="ready"]')).toHaveCount(4);
});

test('Print hands the plan to the browser\'s print, which saves as PDF', async ({ page }) => {
  await page.addInitScript(() => {
    window.__printed = 0;
    window.print = () => {
      window.__printed += 1;
    };
  });
  const job = jobRecord('succeeded');
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  await page.getByRole('button', { name: 'Print', exact: true }).click();
  expect(await page.evaluate(() => window.__printed)).toBe(1);
});

/** Patient 360, with this patient's generations newest first. */
function patient360(job: JobRecord): ExtraRoute {
  return async (route, path, method) => {
    const json = (body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }).then(() => true);
    if (path === `/plans/patient/${PATIENT_ID}`) return json([{ plan_id: 91, diagnosis: 'Post-stroke left hemiparesis', status: 'delivered', created_at: '2026-09-12T10:10:01Z' }]);
    if (path === '/plans/jobs' && method === 'GET') {
      return json({ items: [
        { job_id: 'jrauthor0001', patient_id: PATIENT_ID, status: 'running', plan_id: null, created_at: '2026-09-12T11:00:00Z' },
        { job_id: job.job_id, patient_id: PATIENT_ID, status: job.status, plan_id: 91, created_at: '2026-09-12T10:00:00Z' },
      ], total: 2, limit: 24, has_next: false, next_cursor: null });
    }
    return false;
  };
}

test('"Create revised plan" on Patient 360 opens the composer for that patient', async ({ page }) => {
  const job = jobRecord('approved');
  await serveJobRecord(page, job, patient360(job));
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
  await page.getByRole('link', { name: 'Create revised plan' }).click();
  await expect(page).toHaveURL(new RegExp(`/dashboard/composer\\?patient_id=${PATIENT_ID}$`));
  await expect(page.locator('#composer-patient')).toHaveValue(/Dilshod Karimov/, { timeout: 60_000 });
});

test('the evidence entry on Patient 360 opens the latest plan at its evidence', async ({ page }) => {
  const job = jobRecord('approved');
  job.result = { ...job.result!, claim_provenance: jobRecord('succeeded').result!.claim_provenance };
  await serveJobRecord(page, job, patient360(job));
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
  const entry = page.getByRole('link', { name: 'Open evidence panel' });
  await expect(entry).toHaveAttribute('href', `/dashboard/composer?job_id=${job.job_id}#evidence`, { timeout: 60_000 });
  await entry.click();
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  await expect(page.locator('#claims [data-section-toggle]')).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('#claims')).toBeInViewport();
});

test('a patient with no plan yet has no evidence entry', async ({ page }) => {
  const job = jobRecord('author-running');
  await serveJobRecord(page, job, async (route, path, method) => {
    const json = (body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }).then(() => true);
    if (path === `/plans/patient/${PATIENT_ID}`) return json([]);
    if (path === '/plans/jobs' && method === 'GET') return json({ items: [{ job_id: job.job_id, patient_id: PATIENT_ID, status: 'running', plan_id: null, created_at: '2026-09-12T11:00:00Z' }], total: 1, limit: 24, has_next: false, next_cursor: null });
    return false;
  });
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
  await expect(page.locator('#p360-generations tr[data-job-id]')).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByRole('link', { name: 'Open evidence panel' })).toHaveCount(0);
});

test('the plan screen embeds no HTML', async ({ page }) => {
  const job = jobRecord('succeeded');
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  await expect(page.locator('iframe, [srcdoc], object, embed')).toHaveCount(0);
});

test('no component renders raw HTML', () => {
  const offenders: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) { walk(full); continue; }
      if (!/\.tsx?$/.test(name)) continue;
      const src = readFileSync(full, 'utf8');
      if (/<iframe|srcDoc|srcdoc/.test(src)) offenders.push(full);
      // The one allowed use: a JSON-LD script whose text is jsonLdText(...),
      // which is data with every script-closing character escaped.
      const uses = src.match(/dangerouslySetInnerHTML/g)?.length ?? 0;
      const jsonLd = src.match(/dangerouslySetInnerHTML=\{\{ __html: jsonLdText\(/g)?.length ?? 0;
      if (uses !== jsonLd || (uses && !src.includes('type="application/ld+json"'))) offenders.push(full);
    }
  };
  walk('src/components');
  walk('src/lib');
  expect(offenders).toEqual([]);
});

test('JSON-LD text cannot close its script or open markup', () => {
  const hostile = { name: '</script><img src=x onerror=alert(1)>', text: 'a & b \u2028 c \u2029' };
  const text = jsonLdText(hostile);
  expect(text).not.toMatch(/[<>&\u2028\u2029]/);
  expect(JSON.parse(text)).toEqual(hostile);
});
