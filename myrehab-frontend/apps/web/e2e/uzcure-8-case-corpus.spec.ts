/**
 * THE OWNER'S EIGHT-CASE CORPUS, THROUGH THE COMPOSER.
 *
 * `UzCure_FINAL_8_cases_2_per_language_over_1000_words` is eight
 * multicomorbidity referrals — two English, two Russian, two Uzbek Latin, two
 * Uzbek Cyrillic, each ~1,200-1,450 words and ~10,000 characters, and each one
 * deliberately carrying no goal, exercise, dose or progression rule.
 *
 * This drives all eight through the doctor's real intake screen against a
 * stubbed API, so it answers the frontend half of "does a real case generate":
 * the case is entered whole, readiness clears, the POST carries the exact text
 * and the right two languages, the run screen advances through the three
 * phases, and the plan screen renders. It cannot answer what the generator
 * does with the case — that needs the live stack, which the release gates own.
 *
 *   UZCURE_CORPUS=<corpus8.json> npx playwright test --project=large-desktop \
 *     e2e/uzcure-8-case-corpus.spec.ts
 */
import { readFileSync } from 'node:fs';

import { expect, test, type Page } from '@playwright/test';

import { API_GLOB, apiPath, CHART, PATIENT_ID, ROSTER, SESSION, planJob, runningJob } from './fixtures/rehab-generation';
import { PLAN_RESULT_RU, PLAN_RESULT_UZ } from './fixtures/rehab-generation-native';

type Case = { n: number; title: string; lang: string; chars: number; words: number; text: string };

const corpusPath = process.env.UZCURE_CORPUS;
const CASES: Case[] = corpusPath ? (JSON.parse(readFileSync(corpusPath, 'utf8')) as Case[]) : [];
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const JOB = 'corpus8job000001';

/** The plan body the generator would write for a reader of this language. */
function bodyFor(lang: string) {
  if (lang === 'ru') return PLAN_RESULT_RU;
  if (lang === 'uz' || lang === 'uz-Cyrl') return PLAN_RESULT_UZ;
  return undefined;
}

/** The run the doctor watches: three phases, then a plan. */
async function mockRun(
  page: Page,
  lang: string,
  seen: { body?: Record<string, unknown>; unmatched: string[] },
) {
  const steps = ['queued', 'assess_patient_context', 'author_grounded_rehabilitation_plan', 'verify_complete_artifact'];
  let read = 0;
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path.startsWith(`/doctor-patient/patient/${PATIENT_ID}/chart`)) return json(CHART);
    if (path.startsWith('/plans/job-receipts/')) return json({}, 404);
    if (path === '/plans/jobs' && method === 'GET') return json({ items: [] });
    if (path === '/plans/jobs' && method === 'POST') {
      seen.body = route.request().postDataJSON() as Record<string, unknown>;
      return json({ job_id: JOB, status: 'queued' }, 202);
    }
    if (path === `/plans/jobs/${JOB}` && method === 'GET') {
      const at = read++;
      if (at < steps.length)
        return json(runningJob(steps[at], { job_id: JOB, poll_after_ms: 200, server_time: new Date().toISOString() }));
      const result = bodyFor(lang);
      return json(
        planJob({
          job_id: JOB,
          output_language: lang.toLowerCase(),
          poll_after_ms: null,
          ...(result ? { result } : {}),
        }),
      );
    }
    // A path this harness does not serve is named, not swallowed: the browser
    // logs its 404 as a console error, and a silent gap here would read as a
    // product defect.
    seen.unmatched.push(`${method} ${path}`);
    return route.fulfill({ status: 404, body: '{}' });
  });
}

test.describe('the eight-case corpus reaches generation in all four languages', () => {
  test.skip(CASES.length === 0, 'set UZCURE_CORPUS to the extracted corpus JSON');

  for (const bundle of CASES) {
    test(`case ${bundle.n} (${bundle.lang}, ${bundle.words} words) is entered whole and generates`, async ({ page }) => {
      test.setTimeout(120_000);
      const noise: string[] = [];
      page.on('console', (m) => m.type() === 'error' && noise.push(m.text().slice(0, 200)));
      page.on('pageerror', (e) => noise.push(`pageerror: ${String(e).slice(0, 200)}`));

      const seen: { body?: Record<string, unknown>; unmatched: string[] } = { unmatched: [] };
      await mockRun(page, bundle.lang, seen);
      await page.addInitScript((lang) => {
        localStorage.setItem('uzcure.lang', lang);
      }, bundle.lang);

      await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
      await page.locator('#composer-patient').fill(String(PATIENT_ID));
      await expect(page.locator('#composer-language')).toBeVisible();

      // The plan is written for the patient in the language of the referral.
      await page.locator('#composer-language').selectOption(bundle.lang.toLowerCase());

      const typed = Date.now();
      await page.locator('#composer-history').fill(bundle.text);
      const typingMs = Date.now() - typed;

      // THE WHOLE CASE IS IN THE FIELD. A truncating editor would lose the
      // comorbidity list, which is the only thing these cases are about.
      await expect
        .poll(() => page.locator('#composer-history').inputValue().then((v) => v.length))
        .toBe(bundle.chars);

      const generate = page.locator('[data-testid="composer-generate"]');
      await expect(generate).toBeEnabled();
      await generate.click();

      await expect.poll(() => seen.body, { timeout: 30_000 }).toBeTruthy();
      const sent = seen.body as Record<string, unknown>;
      expect(String(sent.case_history_text)).toHaveLength(bundle.chars);
      expect(String(sent.case_history_text)).toBe(bundle.text);
      // The plan's language and the doctor's are separate fields; a refusal is
      // written for the doctor, the plan for the patient.
      expect(sent.output_language).toBe(bundle.lang.toLowerCase());
      expect(sent.clinician_language).toBe(bundle.lang);

      // The run screen, then the plan.
      await expect(page).toHaveURL(new RegExp(`job_id=${JOB}`));
      const ready = Date.now();
      await expect(page.locator('[data-testid="plan-workspace"]')).toBeVisible({ timeout: 60_000 });
      const renderMs = Date.now() - ready;

      expect(seen.unmatched, `this harness does not serve: ${seen.unmatched.join(', ')}`).toEqual([]);
      expect(noise, noise.join(' | ')).toEqual([]);
      test.info().annotations.push({
        type: 'timing',
        description: `case ${bundle.n} ${bundle.lang}: fill ${typingMs}ms, run->plan ${renderMs}ms, ${bundle.chars} chars`,
      });
    });
  }
});
