/* A-FE-4: no mixed or untranslated text on the doctor's screens in any of the
 * four languages, and no English painted under a claimed language while the
 * corpus loads. Fixture-driven (page.route), so it runs the same against the
 * local stack (P4 gate 10) and needs no API.
 *
 * Untranslated, per UI language, in text whose nearest [lang] is the UI
 * language:
 *   ru, uz-Cyrl  a Latin word of four letters or more, outside a short list of
 *                product names and units;
 *   uz           two or more distinct English function words;
 *   all four     a corpus key rendered as text.
 * Text marked as another language (the plan body, written in the patient's
 * language) is not untranslated. Text painted while the document still claims
 * the default language is the prerendered default copy, which
 * check-no-visibility-gate requires. Server data (names, diagnoses, the plan, a
 * refusal's own words) is removed first: it is the record, not the interface. */
import { expect, test, type Page } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';
import { CHART, ROSTER, SESSION } from './fixtures/rehab-generation';
import { PATIENT_ID, jobRecord, serveJobRecord, type ExtraRoute, type JobRecordName } from './fixtures/job-records';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Lang = (typeof LANGS)[number];

declare global {
  interface Window {
    __sweep: { collect: () => string[]; flash: Set<string> };
    __painted: Set<string>;
  }
}

function strings(value: unknown, out: string[] = []): string[] {
  if (typeof value === 'string') out.push(value.trim());
  else if (Array.isArray(value)) value.forEach((item) => strings(item, out));
  else if (value && typeof value === 'object') Object.values(value).forEach((item) => strings(item, out));
  return out;
}

/** The detector, installed before any page script, recording every hit that is ever painted. */
async function installSweep(page: Page, lang: Lang, served: string[]) {
  await page.addInitScript(({ lang, served, keys }) => {
    const BRANDS = /\b(?:UzCure|MyHub|MDT|PubMed|PMID|DOI|HTTPS?|PDF|MP4|WebM|MB|KB|ID|SpO2|RPE|Borg|mmHg|bpm)\b/g;
    const FUNCTION_WORDS = new Set(['the', 'and', 'with', 'this', 'that', 'your', 'from', 'was', 'has', 'are', 'been', 'will', 'could', 'would', 'should', 'which', 'before', 'after', 'into', 'there', 'their', 'what', 'when']);
    /* English interface words that are never Uzbek: under uz, one alone is untranslated copy ("Loading…"). */
    const NEVER_UZBEK = new Set(['loading', 'save', 'cancel', 'retry', 'error', 'close', 'back', 'next', 'submit', 'delete', 'edit', 'search', 'open', 'settings', 'the', 'and', 'of', 'your', 'with', 'for', 'this', 'from', 'will']);
    const keySet = new Set(keys);
    const data = served.filter((s) => s.length >= 3).sort((a, b) => b.length - a.length);
    const untranslated = (raw: string): boolean => {
      let text = raw;
      for (const s of data) text = text.split(s).join(' ');
      if (text.split(/\s+/).some((token) => /[._]/.test(token) && keySet.has(token.replace(/[^A-Za-z0-9_.-]+$/, '')))) return true;
      if (lang === 'en') return false;
      const words = text.replace(BRANDS, ' ').split(/[^A-Za-z0-9_.]+/).filter((word) => /^[A-Za-z]+$/.test(word));
      if (lang === 'uz') {
        // Whole words, with ʻ (U+02BB) and ʼ (U+02BC) inside them, so a Latin fragment of an Uzbek word never matches.
        if (text.replace(BRANDS, ' ').toLowerCase().split(/[^a-zʻʼ]+/).some((word) => NEVER_UZBEK.has(word))) return true;
        return new Set(words.map((word) => word.toLowerCase()).filter((word) => FUNCTION_WORDS.has(word))).size >= 2;
      }
      return words.some((word) => word.length >= 4);
    };
    /* Script, style and code text is not interface prose; its element kind is
       what it is, so it is read off the node, not matched as a shape. */
    const NOT_PROSE = (element: Element) => {
      for (let at: Element | null = element; at; at = at.parentElement) if (['SCRIPT', 'STYLE', 'CODE'].includes(at.tagName)) return true;
      return false;
    };
    const collect = (): string[] => {
      const main = document.querySelector('main');
      if (!main) return [];
      const hits: string[] = [];
      const walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const element = node.parentElement;
        if (!element || element.closest('[translate="no"],[hidden]') || NOT_PROSE(element)) continue;
        if ((element.closest('[lang]')?.getAttribute('lang') ?? '').toLowerCase() !== lang.toLowerCase()) continue;
        const text = (node.textContent ?? '').replace(/\s+/g, ' ').trim();
        if (text && untranslated(text)) hits.push(text);
      }
      return hits;
    };
    const flash = new Set<string>();
    let scheduled = false;
    new MutationObserver(() => {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => {
        scheduled = false;
        for (const hit of collect()) flash.add(hit);
      });
    }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['lang'] });
    window.__sweep = { collect, flash };
  }, { lang, served, keys: Object.keys(en) });
}

const P360_PLANS = [{ plan_id: 91, diagnosis: 'Post-stroke left hemiparesis', status: 'delivered', created_at: '2026-09-12T10:10:01Z' }];
const P360_JOBS = {
  items: [
    { job_id: 'jrauthor0001', patient_id: PATIENT_ID, status: 'running', plan_id: null, created_at: '2026-09-12T11:00:00Z' },
    { job_id: 'jrapproved0001', patient_id: PATIENT_ID, status: 'approved', plan_id: 91, created_at: '2026-09-12T10:00:00Z' },
    { job_id: 'jrheld0001', patient_id: PATIENT_ID, status: 'needs_clinician_input', plan_id: null, created_at: '2026-09-11T09:00:00Z' },
  ],
  total: 3, limit: 24, has_next: false, next_cursor: null,
};
const patient360 = (jobs: unknown = P360_JOBS): ExtraRoute => async (route, path, method) => {
  const json = (body: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  if (path === `/plans/patient/${PATIENT_ID}`) return json(P360_PLANS).then(() => true);
  if (path === '/plans/jobs' && method === 'GET') return json(jobs).then(() => true);
  return false;
};

/* The patient's own language, which the composer's "Automatic" option names
   (the roster carries it as primary_language). */
const patientLanguage: ExtraRoute = async (route, path) => {
  if (path !== '/doctor-patient/my') return false;
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(ROSTER.map((patient) => ({ ...patient, primary_language: 'uz' }))) });
  return true;
};

const SCREENS: Array<{ name: string; job: JobRecordName; url: (jobId: string) => string; settled: string; p360?: boolean; extra?: ExtraRoute }> = [
  { name: 'input', job: 'succeeded', url: () => `/dashboard/composer?patient_id=${PATIENT_ID}`, settled: '[data-screen="input"]', extra: patientLanguage },
  { name: 'progress', job: 'author-running', url: (id) => `/dashboard/composer?job_id=${id}`, settled: '[data-screen="progress"]' },
  { name: 'held', job: 'needs-clinician-input', url: (id) => `/dashboard/composer?job_id=${id}`, settled: '[data-progression-state="clinical_review_required"]' },
  { name: 'technical failure', job: 'failed-technical-retryable', url: (id) => `/dashboard/composer?job_id=${id}`, settled: '[data-progression-state="technical_failure"]' },
  { name: 'plan', job: 'succeeded', url: (id) => `/dashboard/composer?job_id=${id}`, settled: '[data-testid="plan-workspace"]' },
  { name: 'Patient 360', job: 'approved', url: () => `/dashboard/patient-chart?patient_id=${PATIENT_ID}`, settled: '#p360-generations', p360: true, extra: patient360() },
];

for (const lang of LANGS) {
  for (const screen of SCREENS) {
    test(`${screen.name} in ${lang}: nothing untranslated, settled or while the corpus loads`, async ({ page }) => {
      const job = jobRecord(screen.job, { poll_after_ms: 60_000 });
      await installSweep(page, lang, strings([job, SESSION, ROSTER, CHART, ...(screen.p360 ? [P360_PLANS, P360_JOBS] : [])]));
      await serveJobRecord(page, job, screen.extra, lang);
      await page.goto(`${basePath}${screen.url(job.job_id)}`);
      await page.locator(screen.settled).first().waitFor({ state: 'visible', timeout: 90_000 });
      await expect(page.locator('html')).toHaveAttribute('lang', lang);
      await page.waitForLoadState('networkidle');
      expect(await page.evaluate(() => window.__sweep.collect()), 'settled').toEqual([]);
      expect(await page.evaluate(() => [...window.__sweep.flash]), 'painted while loading').toEqual([]);
    });
  }
}

test('switching language keeps the screen in the current language until the new corpus is in', async ({ page }) => {
  const table = (corpus: unknown) => corpus as Record<string, string>;
  const englishOnly = Object.entries(table(en))
    .filter(([key, value]) => value.length >= 12 && value !== table(ru)[key] && value !== table(uzCyrl)[key])
    .map(([, value]) => value);
  const job = jobRecord('succeeded');
  await serveJobRecord(page, job, undefined, 'ru');
  await page.addInitScript(() => {
    const painted = new Set<string>();
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.type === 'characterData' ? [record.target] : [...record.addedNodes]) {
          const text = (node.textContent ?? '').replace(/\s+/g, ' ').trim();
          if (text) painted.add(text);
        }
      }
    }).observe(document, { subtree: true, childList: true, characterData: true });
    window.__painted = painted;
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  await page.evaluate(() => window.__painted.clear());
  await page.locator('button[aria-haspopup="menu"][aria-label$=": Русский"]').click();
  await page.getByRole('menuitemradio', { name: /Ўзбекча/ }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'uz-Cyrl');
  await page.waitForLoadState('networkidle');
  const painted = await page.evaluate(() => [...window.__painted]);
  expect(painted.filter((text) => englishOnly.some((english) => text.includes(english)))).toEqual([]);
});

test('the uz detector catches a lone English interface word, and passes one marked as English', async ({ page }) => {
  const job = jobRecord('succeeded', { poll_after_ms: 60_000 });
  await installSweep(page, 'uz', strings([job, SESSION, ROSTER, CHART]));
  await serveJobRecord(page, job, undefined, 'uz');
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => {
    const lone = document.createElement('p');
    lone.textContent = 'Loading…';
    const marked = document.createElement('p');
    marked.lang = 'en';
    marked.textContent = 'Save';
    document.querySelector('main')?.append(lone, marked);
  });
  expect(await page.evaluate(() => window.__sweep.collect())).toEqual(['Loading…']);
});

test('a language that fails to load says so over the current screen, and its retry switches', async ({ page }) => {
  // The uz-Cyrl corpus chunk, recognised by one of its own sentences.
  const marker = uzCyrl.codeUnrecognised;
  let failing = true;
  let aborted = 0;
  await page.route('**/_next/static/chunks/**', async (route) => {
    const response = await route.fetch();
    const body = await response.text();
    if (failing && body.includes(marker)) {
      aborted += 1;
      return route.abort();
    }
    return route.fulfill({ response, body });
  });
  const job = jobRecord('succeeded');
  await serveJobRecord(page, job, undefined, 'ru');
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  const workspace = page.getByTestId('plan-workspace');
  await workspace.waitFor({ state: 'visible', timeout: 90_000 });
  await page.locator('button[aria-haspopup="menu"][aria-label$=": Русский"]').click();
  await page.getByRole('menuitemradio', { name: /Ўзбекча/ }).click();
  await expect.poll(() => aborted, { message: 'the uz-Cyrl corpus request was failed' }).toBeGreaterThan(0);
  const recovery = page.locator('[data-locale-recovery]');
  await expect(recovery).toContainText(ru.rehabLocaleLoadError);
  await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
  await expect(workspace, 'the alert does not take the screen away').toBeVisible();
  failing = false;
  await recovery.getByRole('button', { name: ru['shared.empty.retry'] }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'uz-Cyrl');
  await expect(recovery).toHaveCount(0);
  await expect(workspace).toBeVisible();
});

test('a refusal reads in the doctor\'s language, with the server\'s own words kept apart (ru)', async ({ page }) => {
  const job = jobRecord('succeeded');
  const words = 'Approval and activation require an explicit reviewed revision.';
  await installSweep(page, 'ru', [...strings([job, SESSION, ROSTER, CHART]), words]);
  await serveJobRecord(page, job, async (route, path, method) => {
    if (path !== `/plans/jobs/${job.job_id}/approve-activate` || method !== 'POST') return false;
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'JOB_NOT_APPROVABLE', message: words }) });
    return true;
  }, 'ru');
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  for (const accept of await page.getByTestId('finding-disposition-accept').all()) await accept.check();
  const withoutVideo = page.getByRole('button', { name: ru.planMediaAcceptWithout });
  while (await withoutVideo.count()) await withoutVideo.first().click();
  await page.locator('#approval-note').fill('Проверено.');
  await page.getByTestId('approve-activate').click();
  await page.locator('[data-dialog-confirm]').click();
  const message = page.locator('#plan-review-message');
  await expect(message).toContainText(ru['refusal.JOB_NOT_APPROVABLE']);
  /* The review gate shows the refusal in the doctor's language only
     (RefusalText showDiagnostics={false}): the server's own English words are
     kept out of the clinical screen entirely, not behind a disclosure. */
  await expect(message).not.toContainText(words);
  await expect(message.locator('[data-refusal-server-words]')).toHaveCount(0);
  expect(await page.evaluate(() => window.__sweep.collect())).toEqual([]);
});

test('an escalation code this screen does not know is named, never dropped, wherever reasons are listed (ru)', async ({ page }) => {
  const job = jobRecord('succeeded', { escalation_level: 'escalated', escalation_reasons: [{ code: 'allergy_hit', count: 2 }, { code: 'new_reason_x' }] });
  await serveJobRecord(page, job, undefined, 'ru');
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 90_000 });
  const reviewAlert = page.locator('[data-plan-review-alert]');
  // Both reasons are named, the known one worded and the unknown one by its code.
  await expect(reviewAlert).toContainText('Найдено конфликтов с аллергией: 2');
  await expect(reviewAlert).toContainText('Отмечено для проверки: new_reason_x');
  const verdict = page.locator('#plan-attention [data-attention]').filter({ hasText: ru.planDecisionVerdict });
  // Two reasons, two sentences: joined with "; ", never run together (final review M4).
  await expect(verdict.locator('[data-attention-detail]')).toHaveText('Найдено конфликтов с аллергией: 2; Отмечено для проверки: new_reason_x');
});

test('a Generate refused because another clinician is generating says so, in the doctor\'s language (ru)', async ({ page }) => {
  await serveJobRecord(page, jobRecord('succeeded'), async (route, path, method) => {
    if (path !== '/plans/jobs' || method !== 'POST') return false;
    // C6: another doctor's generation for this patient is active (P2-T7).
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code: 'PATIENT_GENERATION_IN_PROGRESS', message: 'Another clinician is already generating a plan for this patient.', details: [], request_id: 'r-409' } }) });
    return true;
  }, 'ru');
  await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill('Пациент 64 лет после ишемического инсульта шесть недель назад, слабость в правой руке, ходит с тростью на короткие расстояния, давление 148/86, принимает аспирин и аторвастатин.');
  // Generate is offered from 20 words of case history (doctor-plans-gate.tsx).
  await expect(page.getByTestId('composer-generate')).toBeEnabled();
  await page.getByTestId('composer-generate').click();
  await expect(page.locator('#composer-message')).toContainText(ru['refusal.PATIENT_GENERATION_IN_PROGRESS']);
});

test('a code the corpus does not name says so in the doctor\'s language (ru)', async ({ page }) => {
  const jobs = { ...P360_JOBS, items: [{ job_id: 'jrpaused0001', patient_id: PATIENT_ID, status: 'paused_by_admin', plan_id: null, created_at: '2026-09-12T11:00:00Z' }] };
  await serveJobRecord(page, jobRecord('approved'), patient360(jobs), 'ru');
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}`);
  await expect(page.locator('#p360-generations tr[data-job-id="jrpaused0001"]')).toContainText('Нераспознанное значение (paused_by_admin)', { timeout: 60_000 });
});
