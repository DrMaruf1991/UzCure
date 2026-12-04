import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

/* LIVE release check of the deployed PREVIEW web (https://preview.uzcure.com).
 *
 * Run only against preview, with the network barrier opened for that one host:
 *   PLAYWRIGHT_BASE_URL=https://preview.uzcure.com
 *   NEXT_PUBLIC_API_BASE_URL=https://preview.uzcure.com/api
 *   UZCURE_NETWORK_ALLOW=preview.uzcure.com
 *   npx playwright test --project=large-desktop e2e/live-preview-release.spec.ts
 * It signs in with the preview's public demo accounts (shown on its login page),
 * makes no paid call and writes nothing but sign-in sessions and refused previews.
 *
 * It proves, as a user meets them:
 *   - G1: every document carries production's headers and the CSP from the one
 *     policy source for preview's API base; no CSP violation occurs anywhere;
 *   - a Doctor opens a plan, sees each exercise's media state, discovers a
 *     registry candidate and previews it; the server's answer is shown as its
 *     reason in en, ru, uz and uz-Cyrl (preview holds 0 licence grants, so
 *     the server refuses 403 and no confirm is reachable; nothing is invented);
 *   - the patient view renders. */
const LIVE = process.env.PLAYWRIGHT_BASE_URL ?? '';
test.skip(!/^https:\/\/preview\.uzcure\.com\/?$/.test(LIVE), 'LIVE preview only (PLAYWRIGHT_BASE_URL=https://preview.uzcure.com)');
test.describe.configure({ mode: 'serial' });

const LANGUAGES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const dictionary = (language: string): Record<string, string> => JSON.parse(readFileSync(`src/locales/${language}.json`, 'utf8'));
const EXPECTED_CSP = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://myrehabvideos.blob.core.windows.net; media-src 'self' blob: https://myrehabvideos.blob.core.windows.net https://preview.uzcure.com; font-src 'self' data:; connect-src 'self' https://preview.uzcure.com https://*.ingest.de.sentry.io https://*.ingest.sentry.io; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'";
const REASON: Record<number, string> = { 403: 'planVideoPermissionUnavailable', 404: 'planVideoGone', 409: 'planVideoPlanChanged', 410: 'planVideoExpired', 422: 'planVideoImportFailed', 429: 'planVideoCapacity', 503: 'planVideoStorageUnavailable' };

type Evidence = { documents: Array<{ url: string; status: number; csp: string | null }>; console: string[]; violations: string[] };

async function observe(page: Page): Promise<Evidence> {
  const evidence: Evidence = { documents: [], console: [], violations: [] };
  page.on('response', response => {
    if (response.request().resourceType() === 'document') evidence.documents.push({ url: response.url(), status: response.status(), csp: response.headers()['content-security-policy'] ?? null });
  });
  page.on('console', message => { if (message.type() === 'error' || /Content.Security.Policy/i.test(message.text())) evidence.console.push(`${message.type()}: ${message.text()}`); });
  await page.exposeFunction('__recordViolation', (entry: string) => { evidence.violations.push(entry); });
  await page.addInitScript(() => document.addEventListener('securitypolicyviolation', event => {
    (window as unknown as { __recordViolation: (entry: string) => void }).__recordViolation(`${event.effectiveDirective} ${event.blockedURI}`);
  }));
  return evidence;
}

async function signIn(page: Page, role: string) {
  await page.goto('/login');
  await page.locator(`[data-demo-account="${role}"]`).click();
  await page.locator('[data-sign-in-submit]').click();
  await page.waitForURL(url => !url.pathname.startsWith('/login'), { timeout: 30_000 });
}

function report(name: string, evidence: Evidence) {
  console.log(`[${name}] documents ${JSON.stringify(evidence.documents.map(d => ({ url: d.url.replace(LIVE.replace(/\/$/, ''), ''), status: d.status, csp: d.csp === EXPECTED_CSP ? 'expected' : d.csp })))}`);
  console.log(`[${name}] console errors/CSP messages ${JSON.stringify(evidence.console)}`);
  console.log(`[${name}] securitypolicyviolation events ${JSON.stringify(evidence.violations)}`);
}

test('preview serves production headers and the single-source CSP on every document', async ({ request }) => {
  for (const path of ['/', '/login', '/dashboard', '/sp/anything']) {
    const response = await request.get(path, { maxRedirects: 0 });
    const headers = response.headers();
    console.log(`[headers] ${path} ${response.status()} csp=${headers['content-security-policy'] === EXPECTED_CSP ? 'expected' : headers['content-security-policy']} xfo=${headers['x-frame-options']} pp=${headers['permissions-policy']} hsts=${headers['strict-transport-security']}`);
    expect(response.status(), path).toBe(200);
    expect(headers['content-security-policy'], path).toBe(EXPECTED_CSP);
    expect(headers['x-frame-options'], path).toBe('DENY');
    expect(headers['permissions-policy'], path).toBe('camera=(), microphone=(), geolocation=(), payment=(), usb=()');
    expect(headers['strict-transport-security'], path).toBe('max-age=31536000; includeSubDomains; preload');
  }
  const build = await request.get('/build.json');
  expect(build.headers()['content-security-policy']).toBe(EXPECTED_CSP);
  console.log(`[headers] build.json ${JSON.stringify(await build.json())}`);
});

test('doctor opens a plan, sees media state and gets the server reason for a candidate preview in four languages', async ({ page }) => {
  test.setTimeout(240_000);
  const evidence = await observe(page);
  await signIn(page, 'doctor');
  const jobs = await page.request.get('/api/plans/jobs?limit=50');
  expect(jobs.status()).toBe(200);
  const items = ((await jobs.json()) as { items: Array<{ job_id: string; status: string; patient_id: number }> }).items.filter(job => job.status === 'succeeded');
  let chosen: { job_id: string; patient_id: number } | null = null;
  for (const job of items) {
    const detail = await page.request.get(`/api/plans/jobs/${job.job_id}`);
    const edit = ((await detail.json()) as { edit_count?: number }).edit_count ?? 0;
    const candidates = await page.request.get(`/api/plans/jobs/${job.job_id}/media/candidates?exercise_path=phases.0.exercises.0&expected_patient_id=${job.patient_id}&expected_edit_count=${edit}`);
    if (candidates.ok() && ((await candidates.json()) as { state: string }).state === 'CANDIDATES_AVAILABLE') { chosen = job; break; }
  }
  expect(chosen, 'a saved plan whose first exercise has a registry candidate').not.toBeNull();
  console.log(`[doctor] plan job ${chosen!.job_id} patient ${chosen!.patient_id}`);
  for (const language of LANGUAGES) {
    const words = dictionary(language);
    await page.evaluate(lang => localStorage.setItem('myrehab_lang', lang), language);
    const previews: number[] = [];
    const onResponse = (response: { url(): string; request(): { method(): string }; status(): number }) => {
      if (response.request().method() === 'POST' && response.url().endsWith('/media/preview')) previews.push(response.status());
    };
    page.on('response', onResponse);
    await page.goto(`/dashboard/composer?job_id=${chosen!.job_id}`);
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    await page.locator('[data-plan-nav="phases"]').first().click();
    const row = page.locator('[data-exercise-row]').first();
    const state = row.locator('[data-media-state]').first();
    await expect(state).toBeVisible();
    console.log(`[doctor ${language}] first exercise media state: ${await state.getAttribute('data-media-state')} "${(await state.innerText()).trim()}"`);
    await row.locator('[data-media-discover]').click();
    await expect(row.locator('[data-media-candidate]').first()).toBeVisible();
    await row.locator('[data-media-candidate-preview]').first().click();
    await expect.poll(() => previews.length, { timeout: 60_000 }).toBe(1);
    const status = previews[0];
    const viewer = page.locator('[data-media-viewer]');
    if (status === 201 || status === 200) {
      await expect(viewer.locator('[data-media-viewer-player]')).toBeVisible();
      console.log(`[doctor ${language}] preview admitted (${status})`);
    } else {
      const key = REASON[status] ?? 'planVideoPreviewFailed';
      const shown = viewer.locator('[data-media-error]');
      await expect(shown).toHaveText(words[key]);
      console.log(`[doctor ${language}] POST /media/preview -> ${status}; shown (${key}): "${await shown.innerText()}"`);
    }
    page.off('response', onResponse);
    await page.keyboard.press('Escape');
  }
  report('doctor', evidence);
  expect(evidence.documents.length).toBeGreaterThan(0);
  for (const document of evidence.documents) expect(document.csp, document.url).toBe(EXPECTED_CSP);
  expect(evidence.violations).toEqual([]);
  expect(evidence.console.filter(line => /Content.Security.Policy/i.test(line))).toEqual([]);
});

/* The patient's Today, as the server's real answer leaves it, in the reader's
   language. THE DEFECT THIS REPLACES: the four languages were loaded back to
   back without waiting for their data (measured: 23 API requests in one second
   → BurstProtectionMiddleware blocked the user, 429 for 300 s), and the test
   still PASSED, because it only checked html[lang] and that <main> existed.
   Now each language loads alone and settles before the next; every API answer
   is recorded, and a 429/5xx, a day that never loaded or the server's English
   on the page fails the test. The production limits are unchanged. */
type TodayAnswer = {
  has_plan?: boolean;
  is_paused?: boolean;
  safety_hold?: boolean;
  day_type?: string | null;
  tasks?: Array<{ name?: string | null }> | null;
  message?: string | null;
  ramp_up_note?: string | null;
  safety_hold_reason?: string | null;
  rest_message?: string | null;
  rest_message_authored?: boolean | null;
};

/** The state copy the reader must see for the server's real answer. */
function expectedStateCopy(words: Record<string, string>, today: TodayAnswer): string[] {
  if (today.has_plan === false) return [words.statNoPlan, words.ptEmptyTasksBody];
  if (today.safety_hold) return [words.ptSafetyHoldTitle];
  if (today.is_paused) return [words.ptPlanPaused];
  if (today.day_type === 'rest') return [words.ptRestDay];
  const names = (today.tasks ?? []).map(task => task.name).filter((name): name is string => Boolean(name));
  return names.length ? [names[0]] : [words.statNoTasksToday, words.ptNoExercisesBody];
}

test('patient view renders in four languages without a CSP violation', async ({ page }) => {
  test.setTimeout(180_000);
  const evidence = await observe(page);
  const answers: Array<{ at: number; status: number; path: string }> = [];
  page.on('response', response => {
    const url = new URL(response.url());
    if (url.pathname.startsWith('/api/')) answers.push({ at: Date.now(), status: response.status(), path: url.pathname });
  });
  await signIn(page, 'patient');
  const landing = new URL(page.url()).pathname;
  expect(landing).toBe('/dashboard/patient-today');
  for (const language of LANGUAGES) {
    const words = dictionary(language);
    await page.evaluate(lang => localStorage.setItem('myrehab_lang', lang), language);
    const todayResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/dashboard/today', { timeout: 30_000 });
    await page.goto(landing);
    const today = await todayResponse;
    // A blocked or failed day is a failure, not a rendered page.
    expect(today.status(), `${language}: GET /dashboard/today`).toBe(200);
    const answer = (await today.json()) as TodayAnswer;
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    const main = page.locator('main').first();
    // Settled: no skeleton left, and the network quiet before the next language.
    await expect(main.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 30_000 });
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => undefined);
    for (const copy of expectedStateCopy(words, answer)) await expect(main, `${language}: the reader's state copy`).toContainText(copy);
    const text = (await main.innerText()).replace(/\s+/g, ' ');
    console.log(`[patient ${language}] ${landing} today=${JSON.stringify({ has_plan: answer.has_plan, is_paused: answer.is_paused, safety_hold: answer.safety_hold, day_type: answer.day_type, tasks: (answer.tasks ?? []).length })}: "${text.slice(0, 240)}"`);
    for (const prose of [answer.message, answer.ramp_up_note, answer.safety_hold_reason, answer.rest_message_authored === true ? null : answer.rest_message]) {
      if (prose) expect(text, `${language}: the server's own text`).not.toContain(prose);
    }
    // One language at a time.
    await page.waitForTimeout(1_500);
  }
  const refused = answers.filter(answer => answer.status === 429 || answer.status >= 500);
  const perSecond = new Map<number, number>();
  for (const answer of answers) perSecond.set(Math.floor(answer.at / 1000), (perSecond.get(Math.floor(answer.at / 1000)) ?? 0) + 1);
  console.log(`[patient] API answers ${answers.length}, busiest second ${Math.max(0, ...perSecond.values())}, refused ${JSON.stringify(refused)}`);
  expect(refused, 'a blocked (429) or failed (5xx) API answer').toEqual([]);
  report('patient', evidence);
  for (const document of evidence.documents) expect(document.csp, document.url).toBe(EXPECTED_CSP);
  expect(evidence.violations).toEqual([]);
  expect(evidence.console.filter(line => /Content.Security.Policy/i.test(line))).toEqual([]);
});
