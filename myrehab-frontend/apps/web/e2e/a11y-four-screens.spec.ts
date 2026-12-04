/* A-FE-8: axe on the doctor's four screens in each of the four languages (input,
 * progress, plan, Patient 360), failing on any serious or critical WCAG 2.2
 * A/AA violation. The whole page is scanned. Fixture-driven, so it needs no API. */
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

import { PATIENT_ID, jobRecord, serveJobRecord, type ExtraRoute, type JobRecordName } from './fixtures/job-records';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const patient360: ExtraRoute = async (route, path, method) => {
  const json = (body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }).then(() => true);
  if (path === `/plans/patient/${PATIENT_ID}`) return json([{ plan_id: 91, diagnosis: 'Post-stroke left hemiparesis', status: 'delivered', created_at: '2026-09-12T10:10:01Z' }]);
  if (path === '/plans/jobs' && method === 'GET') {
    return json({ items: [{ job_id: 'jrapproved0001', patient_id: PATIENT_ID, status: 'approved', plan_id: 91, created_at: '2026-09-12T10:00:00Z' }], total: 1, limit: 24, has_next: false, next_cursor: null });
  }
  return false;
};

const SCREENS: Array<{ name: string; job: JobRecordName; url: (jobId: string) => string; ready: string; extra?: ExtraRoute }> = [
  { name: 'input', job: 'succeeded', url: () => `/dashboard/composer?patient_id=${PATIENT_ID}`, ready: '[data-screen="input"]' },
  { name: 'progress', job: 'author-running', url: (id) => `/dashboard/composer?job_id=${id}`, ready: '[data-screen="progress"]' },
  { name: 'plan', job: 'succeeded', url: (id) => `/dashboard/composer?job_id=${id}`, ready: '[data-testid="plan-workspace"]' },
  { name: 'Patient 360', job: 'approved', url: () => `/dashboard/patient-chart?patient_id=${PATIENT_ID}`, ready: '#p360-generations', extra: patient360 },
];

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  for (const screen of SCREENS) {
    test(`${screen.name} in ${lang}: no serious or critical axe violation`, async ({ page }) => {
      const job = jobRecord(screen.job, { poll_after_ms: 60_000 });
      await serveJobRecord(page, job, screen.extra, lang);
      await page.goto(`${basePath}${screen.url(job.job_id)}`);
      await page.locator(screen.ready).first().waitFor({ state: 'visible', timeout: 90_000 });
      await page.waitForLoadState('networkidle');
      const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
      const serious = results.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical');
      expect(serious.map((v) => `${v.id}: ${v.help} (${v.nodes.length}) ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);
    });
  }
}
