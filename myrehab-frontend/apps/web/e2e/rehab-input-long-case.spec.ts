import { expect, test, type Page } from '@playwright/test';
import { API_GLOB } from './support/local-api';

/**
 * A real rehabilitation case is not a paragraph.
 *
 * Discharge summaries, operative notes, medication reviews and functional
 * assessments arrive together. The case history is 20 to 900 words (owner,
 * 2026-09-29; a2d0b065 — the backend enforces the same numbers at admission
 * and refuses rather than truncates). The screen has to
 * take a case at the ceiling, send all of it, and stay the same shape while it
 * does — on this layout that is not free, because at 960px and wider the whole
 * screen is `height:100dvh; overflow:hidden` and the case-history field is
 * sized from whatever the other rows leave.
 *
 * Two lengths, both far past what the editor shows at once and the second at
 * the ceiling exactly, and three viewports: an office desktop, a 1366x768
 * laptop and a 1024 Chromebook-class screen.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const SESSION = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false
};

/** ~9 words per repetition, so the word count is set by the multiplier. */
const SENTENCE =
  'Persistent right-sided weakness with a hemiparetic gait pattern was recorded. ';

/** Exactly `words` words of case text. */
function caseOf(words: number): string {
  const unit = SENTENCE.trim().split(/\s+/);
  return Array.from({ length: words }, (_, index) => unit[index % unit.length]).join(' ');
}

async function mockIntake(page: Page, submitted: { body?: Record<string, unknown> }) {
  await page.route(API_GLOB, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my')
      return json([
        { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' }
      ]);
    if (path === '/plans/jobs' && request.method() === 'POST') {
      submitted.body = request.postDataJSON() as Record<string, unknown>;
      return json({ job_id: 'longcasejob0001', status: 'queued' }, 202);
    }
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === '/plans/jobs/longcasejob0001')
      return json({
        job_id: 'longcasejob0001',
        status: 'queued',
        progress_step: 'queued',
        created_at: '2026-09-04T00:00:00.000Z'
      });
    return route.fulfill({ status: 404, body: '{}' });
  });
}

async function layoutMetrics(page: Page) {
  return page.evaluate(() => {
    const box = (selector: string) => {
      const element = document.querySelector(selector);
      return element ? element.getBoundingClientRect() : null;
    };
    const textarea = box('#composer-history');
    const action = box('[data-screen="input"] [data-testid="composer-generate"]');
    const offenders = [...document.querySelectorAll<HTMLElement>('body *')]
      .filter((element) => {
        const rect = element.getBoundingClientRect();
        return (
          rect.right > document.documentElement.clientWidth + 1 || rect.left < -1
        );
      })
      .slice(0, 8)
      .map((element) => `${element.tagName}.${String(element.className).slice(0, 40)}`);
    return {
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      scrollHeight: document.documentElement.scrollHeight,
      clientHeight: document.documentElement.clientHeight,
      textareaHeight: Math.round(textarea?.height ?? 0),
      textareaScrolls: (document.querySelector('#composer-history') as HTMLTextAreaElement | null)
        ? (document.querySelector('#composer-history') as HTMLTextAreaElement).scrollHeight >
          (document.querySelector('#composer-history') as HTMLTextAreaElement).clientHeight
        : false,
      actionBottom: Math.round(action?.bottom ?? 0),
      offenders
    };
  });
}

for (const size of [
  { name: 'office desktop 1440', width: 1440, height: 900 },
  { name: 'laptop 1366x768', width: 1366, height: 768 },
  { name: 'Chromebook 1024', width: 1024, height: 820 }
] as const) {
  for (const words of [500, 900] as const) {
    test(`a ${words}-word case is enterable and does not deform ${size.name}`, async ({ page }) => {
      await page.setViewportSize({ width: size.width, height: size.height });
      const submitted: { body?: Record<string, unknown> } = {};
      await mockIntake(page, submitted);
      await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
      await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');

      const text = caseOf(words);
      await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(text);

      // The doctor is told how big the case is against the limit, in their own locale's digits.
      await expect(page.getByTestId('composer-word-counter')).toHaveText(new RegExp(`^${words} / 900 words$`));

      const metrics = await layoutMetrics(page);
      expect(metrics.offenders, JSON.stringify(metrics)).toEqual([]);
      expect(metrics.scrollWidth, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.clientWidth);
      /* SUPERSEDED CONTRACT, REPLACED BY MEASUREMENT.
         Cycle 12 required the field to grow with the case so that the page was
         the only scroller. Measured on production 7f7cfca (2026-09-06) that is
         what made the screen unusable: the editor grew from 323 px to 1,978 px
         as a doctor typed, the document grew with it from 1,450 px to 2,520 px
         and Chrome scrolled the page to follow the caret on every line. The
         contract now is the owner's: the case scrolls INSIDE the editor and the
         page does not grow — so a 1,100-word case and a 5,200-word case occupy
         exactly the same screen. `layout-contract.spec.ts` holds the page
         still; this holds the field usable and the action reachable. */
      /* 192px is the editor's CSS floor (12rem), as composer-stable-layout
         asserts; 200 was a number that held only while the furniture around
         the editor was a guess. On the 1024px Chromebook the patient card and
         the two-column rail put the editor at that floor (2026-09-25). */
      /* From xl (1280px) the rebuilt intake (2026-09-28) gives the editor what
         the column leaves, down to its 6rem floor; below xl it keeps 12 rows. */
      expect(metrics.textareaHeight, JSON.stringify(metrics)).toBeGreaterThanOrEqual(size.width >= 1280 ? 96 : 192);
      expect(metrics.textareaScrolls, JSON.stringify(metrics)).toBe(true);
      /* Generate is on the first screen at every width: in the rail from xl
         (1280px), pinned to the viewport's bottom below it (2026-09-28). */
      expect(metrics.actionBottom, JSON.stringify(metrics)).toBeLessThanOrEqual(size.height);
      expect(metrics.actionBottom, JSON.stringify(metrics)).toBeGreaterThan(0);

      await page.getByRole('button', { name: 'Generate rehabilitation plan' }).click();
      await expect.poll(() => submitted.body).toBeTruthy();

      const sent = String(submitted.body?.case_history_text ?? '');
      // Every character of the case, exactly as written: the goal field is
      // gone (2026-09-05), so the case history IS the request.
      expect(sent).toBe(text.trim());
      expect(sent.split(/\s+/).filter(Boolean).length).toBe(words);
    });
  }
}

test('a case past the generator ceiling is kept whole and not sent, and says why', async ({ page }) => {
  /* The ceiling is 900 words (owner, 2026-09-29; a2d0b065).
     A case pasted past the cap used to be cut at it and sent: clinical
     text lost without a word. Since f830ead2 nothing the doctor wrote is
     dropped: the text stays whole, Generate is unavailable, and the reason is
     said — the counter names the count against the limit and the footer says
     the case is too long; at the ceiling exactly, it is sendable. */
  const submitted: { body?: Record<string, unknown> } = {};
  await mockIntake(page, submitted);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  const history = page.getByRole('textbox', { name: 'Case history', exact: true });
  const generate = page.getByRole('button', { name: 'Generate rehabilitation plan' });
  const oversized = caseOf(9000);
  expect(oversized.length).toBeGreaterThan(50000);
  await history.fill(oversized);
  expect(await history.evaluate((element) => (element as HTMLTextAreaElement).value.length)).toBe(oversized.length);
  await expect(generate).toBeDisabled();
  await expect(page.getByText('The case is too long to send.').first()).toBeVisible();
  await expect(page.getByTestId('composer-word-counter')).toHaveText(/^9,000 \/ 900 words$/);
  const limit = page.locator('#composer-history-limit');
  await expect(limit).toHaveCount(1);
  await expect(limit).toHaveText(/^The case history is 9,000 words; the limit is 900\./);
  await expect(limit).toBeVisible();
  await expect(page.locator('[data-composer-readiness]').getByText(/^The case history is 9,000 words; the limit is 900\./)).toBeVisible();
  // One word past the ceiling: still whole, still not sendable.
  const oneOver = caseOf(901);
  await history.fill(oneOver);
  await expect(history).toHaveValue(oneOver);
  await expect(generate).toBeDisabled();
  await expect(page.getByText('The case is too long to send.').first()).toBeVisible();
  // At the ceiling: sendable, and nothing says it is too long.
  await history.fill(caseOf(900));
  await expect(generate).toBeEnabled();
  await expect(page.getByText('The case is too long to send.')).toHaveCount(0);
  expect(submitted.body, 'nothing was sent while the case was over the ceiling').toBeUndefined();
});

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`a valid 20-word case over the obsolete character ceiling is sent intact — ${lang}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
    const submitted: { body?: Record<string, unknown> } = {};
    await mockIntake(page, submitted);
    await page.goto(`${basePath}/dashboard/composer?patient_id=42`, { waitUntil: 'domcontentloaded' });
    const token = ({ en: 'patient', ru: 'пациент', uz: 'bemor', 'uz-Cyrl': 'бемор' } as const)[lang].repeat(700);
    const history = Array(20).fill(token).join(' ');
    expect(history.length).toBeGreaterThan(50000);
    await page.locator('#composer-history').fill(history);
    await expect(page.locator('#composer-history')).toHaveValue(history);
    await expect(page.getByTestId('composer-word-counter')).toContainText('20 / 900');
    await expect(page.getByTestId('composer-generate')).toBeEnabled();
    await page.getByTestId('composer-generate').click();
    await expect.poll(() => submitted.body?.case_history_text).toBe(history);
  });
}
