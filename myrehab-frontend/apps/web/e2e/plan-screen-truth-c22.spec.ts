import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi } from './fixtures/rehab-generation';
import enStopped from './fixtures/job-records/c22/en-stopped-technical-bfeaf29f.json';
import ruFailed from './fixtures/job-records/c22/ru-failed-verify-270c0634.json';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

/* THE FOUR CANDIDATE-22 JOBS AS THE DOCTOR READ THEM (Astra, staging 2026-10-17,
 * artifacts/claude-four-cases-c22/ASTRA-C22-SCREENS.md). Two of the records the
 * staging API returned are served here unchanged (patient id aside): the ru job
 * whose verify stage FAILED with PROVIDER_REQUEST_INVALID, retryable:false, and
 * the en job that stopped for a technical reason with a draft holding no plan.
 * Each check below failed on the deployed web build 427f1a65 and names the
 * finding it closes. Fixture transport, no provider. */
test.describe.configure({ mode: 'parallel' });

const LOCALES = { en, ru, uz, 'uz-Cyrl': uzCyrl } as const;
type Lang = keyof typeof LOCALES;
const word = (lang: Lang, key: string): string => (LOCALES[lang] as Record<string, string>)[key];

async function openJob(page: Page, lang: Lang, job: Record<string, unknown>, width = 1366, height = 768) {
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript((code) => { localStorage.setItem('uzcure.lang', code); localStorage.setItem('myrehab_lang', code); }, lang);
  await mockRehabApi(page, { job });
  await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
}

const countIn = (page: Page, selector: string, sentence: string) => page.locator(selector).first().evaluate((node, text) => {
  const haystack = node.textContent ?? '';
  let count = 0;
  for (let at = haystack.indexOf(text); at >= 0; at = haystack.indexOf(text, at + text.length)) count++;
  return count;
}, sentence);

for (const lang of Object.keys(LOCALES) as Lang[]) {
  test(`F1: a verify stage the record marks failed is never announced as completed in ${lang}`, async ({ page }) => {
    await openJob(page, lang, ruFailed);
    const ticker = page.locator('[data-progression-ticker]');
    await expect(ticker).toBeVisible();
    await expect(ticker).toContainText(word(lang, 'prog.state.stopped'));
    await expect(ticker).not.toContainText(word(lang, 'prog.state.done'));
    // the same word as the stage list prints for that row
    await expect(page.locator('[data-progression-outcome="technical_failure"]')).toBeVisible();
  });

  test(`F2: a failure the record marks retryable:false never advises a retry in ${lang}`, async ({ page }) => {
    await openJob(page, lang, ruFailed);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome).toBeVisible();
    await expect(outcome).toContainText(word(lang, 'composerRefusedNotRetryable'));
    await expect(outcome).not.toContainText(word(lang, 'composerRefusedWrite'));
    await expect(outcome.locator('[data-outcome-action="retry"]')).toHaveCount(0);
    await expect(outcome).not.toContainText('Reasons:');
  });
}

test('F8: a record with one glance cell gives it the whole line', async ({ page }) => {
  await openJob(page, 'en', enStopped, 1366, 768);
  await expect(page.locator('[data-plan-technical-stop]')).toBeVisible();
  const glance = page.locator('[data-plan-glance]');
  await expect(glance).toHaveAttribute('data-plan-glance-cells', '1');
  const cell = glance.locator('[data-plan-glance-cell="concern"]');
  const widths = await Promise.all([glance.boundingBox(), cell.boundingBox()]);
  expect(widths[0] && widths[1] && widths[1].width / widths[0].width, JSON.stringify(widths)).toBeGreaterThan(0.9);
});

test('F9: a record with no plan draws no plan scaffold; writing starts from the record\'s own task', async ({ page }) => {
  await openJob(page, 'en', enStopped, 1920, 1080);
  await expect(page.locator('[data-plan-technical-stop]')).toBeVisible();
  // no blank title row: no diagnosis, no pencil, no visible title box
  await expect(page.locator('[data-plan-edit-diagnosis]')).toHaveCount(0);
  const title = await page.locator('#plan-band-title').boundingBox();
  expect(title?.height ?? 0).toBeLessThanOrEqual(1);
  // no section of a plan the record does not hold, and no strip entry for one
  for (const id of ['overview', 'goals', 'phases', 'monitoring', 'history']) {
    await expect(page.locator(`[data-plan-nav="${id}"]`), id).toHaveCount(0);
    await expect(page.locator(`#${id}`), id).toHaveCount(0);
  }
  await expect(page.locator('[data-start-date-default]')).toHaveCount(0);
  await expect(page.locator('[data-edit-add="phases"]')).toHaveCount(0);
  expect(await countIn(page, '[data-plan-workstation]', word('en', 'planMedEmpty'))).toBe(0);
  // what the record holds stays: the case's medicines, its facts, its findings and decisions
  await expect(page.locator('[data-med-missing]')).toHaveCount(1);
  await expect(page.locator('#context')).toHaveCount(1);
  await expect(page.locator('[data-plan-abstention]')).toHaveCount(1);
  await expect(page.locator('[data-plan-decision-bar]')).toBeVisible();
  // the draft is still the doctor's to write (never-fail d34): from the record's DRAFT_HAS_NO_PLAN task
  const write = page.locator('[data-plan-write-plan]');
  await expect(write).toHaveCount(1);
  // the task sits in the safety bar, a collapsed <details>; open it as the rail's blocker does
  await page.evaluate(() => { const bar = document.getElementById('plan-safety-bar') as HTMLDetailsElement | null; if (bar) bar.open = true; });
  await write.scrollIntoViewIfNeeded();
  await write.click();
  await expect(page.locator('[data-edit-add="phases"]')).toBeVisible();
  await expect(page.locator('[data-plan-nav="phases"]')).toHaveCount(1);
});

test('F7: each finding is stated once, and the technical stop is not restated by its finding', async ({ page }) => {
  await openJob(page, 'en', enStopped, 1920, 1080);
  await expect(page.locator('[data-plan-technical-stop]')).toBeVisible();
  const findings = (enStopped.result.findings as Array<{ code: string; detail: string }>);
  const detailOf = (code: string) => findings.find((row) => row.code === code)!.detail;
  // the record's words once; the code's own headline heads the finding once (test-finding-headlines),
  // and when headline and record say the same sentence it is printed once, never twice
  for (const code of ['MEDICATION_LABEL_NOT_REQUESTED', 'ACUTE_SIGNAL_PRESENT', 'ACUTE_RISK_UNRESOLVED', 'CLINICAL_SAFETY_REVIEW', 'SOURCE_DOSE_SENTENCES_UNCOVERED']) {
    expect(await countIn(page, '[data-plan-workstation]', detailOf(code)), code).toBe(1);
    expect(await countIn(page, '[data-plan-workstation]', word('en', `finding.${code}`)), `${code} headline`).toBe(1);
  }
  // the stop's cause is the abstention alert's record sentence, once; its finding does not restate it
  expect(await countIn(page, '[data-plan-workstation]', enStopped.result.abstention_reason)).toBe(1);
  expect(await countIn(page, '[data-plan-workstation]', word('en', 'finding.GENERATION_DRAFT_JOB_LIMIT'))).toBe(0);
  await expect(page.locator('[data-review-note="finding_group:GENERATION_DRAFT_JOB_LIMIT"]')).toHaveCount(0);
});

for (const lang of ['ru', 'uz', 'uz-Cyrl'] as const) {
  test(`F6: the dose-coverage finding and the fact count are certified in ${lang}`, async ({ page }) => {
    await openJob(page, lang, enStopped, 1920, 1080);
    await expect(page.locator('[data-plan-technical-stop]')).toBeVisible();
    // the en record's detail is tagged English; the interface-language headline is the locale's own sentence
    expect(await countIn(page, '[data-plan-workstation]', word(lang, 'finding.SOURCE_DOSE_SENTENCES_UNCOVERED'))).toBe(1);
    await expect(page.locator('#context')).toHaveCount(1);
    const missing = await page.evaluate(() => (window as unknown as { __uzcureMissingTranslations?: Record<string, string[]> }).__uzcureMissingTranslations?.[document.documentElement.lang] ?? []);
    expect(missing.filter((key) => key.startsWith('finding.') || key.startsWith('planFactCountLower.'))).toEqual([]);
  });
}
