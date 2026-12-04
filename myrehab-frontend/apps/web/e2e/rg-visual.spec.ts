/* Visual regression and accessibility for the three rehabilitation-generation
 * screens, on real-shaped payloads (e2e/fixtures/rehab-generation.ts).
 *
 * States: Input — empty, populated, long case; Progress — phase 1, 2, 3, held,
 * review required, failure, complete; Plan — the full document, in en at three
 * viewports and in ru / uz / uz-Cyrl at the office size. Every state also runs
 * axe (WCAG 2.2 A/AA tags) and fails on serious or critical violations.
 *
 * Every viewport runs in all four languages; the progression is also shot under
 * reduced motion, and one keyboard test proves the stage does not trap Tab.
 *
 * Update baselines deliberately: `npx playwright test e2e/rg-visual.spec.ts
 * --update-snapshots`. A diff is a design change to be reviewed, not noise.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import {
  LONG_CASE,
  PATIENT_ID,
  PLAN_JOB,
  RUN_JOB,
  failedJob,
  heldJob,
  mockRehabApi,
  planJob,
  runningJob,
} from './fixtures/rehab-generation';
import { PLAN_RESULT_RU, PLAN_RESULT_UZ } from './fixtures/rehab-generation-native';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const VIEWPORTS = {
  office: { width: 1920, height: 1080 },
  laptop: { width: 1366, height: 768 },
  chromebook: { width: 1280, height: 720 },
  office1440: { width: 1440, height: 900 },
  office1536: { width: 1536, height: 864 },
  office1600: { width: 1600, height: 900 },
} as const;
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

async function withLang(page: Page, lang: string) {
  await page.addInitScript((l) => {
    try {
      localStorage.setItem('myrehab_lang', l as string);
      localStorage.setItem('uz.lang', l as string);
    } catch {
      /* private mode */
    }
  }, lang);
}

async function settle(page: Page) {
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => document.fonts.ready);
  /* EVERY BOX THAT SCROLLS STARTS AT ITS TOP.
     Since cycle 27 the case editor scrolls inside itself and a held run's
     clinical detail may too, so a capture taken after typing or after a jump
     recorded wherever the caret happened to leave the box: 24 captures differed
     between two runs of the identical build (2026-09-06). A screenshot must be
     a function of the state, not of the last scroll. */
  await page.evaluate(() => {
    for (const el of document.querySelectorAll<HTMLElement>('*')) {
      if (el.scrollTop) el.scrollTop = 0;
      if (el.scrollLeft) el.scrollLeft = 0;
    }
    window.scrollTo(0, 0);
  });
  await page.waitForTimeout(400);
}

async function a11y(page: Page, name: string) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .exclude('.uz-app nav.uz-sidebar')
    .analyze();
  const serious = results.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical');
  expect(
    serious.map((v) => `${v.id}: ${v.help} (${v.nodes.length}) ${v.nodes[0]?.target.join(' ')}`),
    `${name}: serious/critical accessibility violations`,
  ).toEqual([]);
}

/* THE WHOLE SCREEN, NOT ITS FIRST WINDOW. Since 4c8b5897 the composer's
   screens scroll inside the workflow panel, and a fullPage capture ends where
   the window does: plan, case input and held-run baselines recorded one window
   of a longer document (a populated case input fell from 1127 to 720 px at the
   Chromebook width; a held run cut off mid-explanation). Before every capture,
   each box that scrolls inside the workflow is laid out at its full height, so
   the page is as long as its content and the capture holds all of it. Returns
   the page height the capture will record. */
async function unclipDocument(page: Page): Promise<number> {
  const height = await page.evaluate(() => {
    const release = (el: HTMLElement) => {
      if (!el.hasAttribute('data-capture-style')) el.setAttribute('data-capture-style', el.getAttribute('style') ?? '');
      el.style.setProperty('height', 'auto', 'important');
      el.style.setProperty('max-height', 'none', 'important');
      el.style.setProperty('overflow', 'visible', 'important');
    };
    const root = document.querySelector<HTMLElement>('.rehab-workflow');
    for (const el of root ? [root, ...root.querySelectorAll<HTMLElement>('*')] : []) {
      const style = getComputedStyle(el);
      if (/(auto|scroll)/.test(style.overflowY) && el.scrollHeight > el.clientHeight) release(el);
    }
    /* The shell above the workflow is pinned to the window (lg:h-dvh) and
       main.rg-main clips (overflow hidden, 843 px at 1440×900, measured): a
       workflow laid out at full height is still cut there unless every
       ancestor is released too. */
    for (let el = root?.parentElement ?? null; el; el = el.parentElement) release(el);
    return document.documentElement.scrollHeight;
  });
  await page.waitForTimeout(200);
  return height;
}

/* The page goes back to the layout a doctor has as soon as the capture is
   taken: axe must check that layout, and scanning a 7000 px flattened page
   crashed the renderer (8 "Target crashed", 2026-09-25). */
async function restoreLayout(page: Page) {
  await page.evaluate(() => {
    for (const el of document.querySelectorAll<HTMLElement>('[data-capture-style]')) {
      const before = el.getAttribute('data-capture-style');
      if (before) el.setAttribute('style', before);
      else el.removeAttribute('style');
      el.removeAttribute('data-capture-style');
    }
  });
}

/** A plan is several windows long: its capture must be too, or it proves nothing below the fold. */
async function expectWholeDocument(page: Page) {
  const viewport = page.viewportSize();
  const height = await unclipDocument(page);
  await restoreLayout(page);
  expect(height, 'the plan capture must hold the whole document, not one window').toBeGreaterThan(2 * (viewport ? viewport.height : 0));
}

async function shot(page: Page, name: string) {
  await unclipDocument(page);
  // A changed frame must still run accessibility checks. Soft visual failures
  // remain failures; they no longer short-circuit the axe gate underneath.
  await expect.soft(page).toHaveScreenshot(`${name}.png`, {
    fullPage: true,
    animations: 'disabled',
    caret: 'hide',
    /* the sticky decision locator paints at the viewport's bottom, which a
       full-page capture places mid-document; it is masked, not hidden. */
    mask: [page.locator('[data-rg-clock]'), page.locator('[datetime]'), page.locator('[data-plan-decision-bar]')],
    maxDiffPixelRatio: 0.01,
    timeout: 45_000,
  });
  await restoreLayout(page);
}

/* A whole-document capture is several windows tall: rendering it twice for a
   stable comparison and running axe over it takes longer than the defaults
   sized for one window (79 timeouts at 5 s / 30 s, 2026-09-25). */
test.describe.configure({ mode: 'parallel', timeout: 120_000 });

for (const [vpName, vp] of Object.entries(VIEWPORTS)) {
  const langs = LANGS;
  for (const lang of langs) {
    test.describe(`${vpName} · ${lang}`, () => {
      test.use({ viewport: vp });

      test('input — empty', async ({ page }) => {
        await withLang(page, lang);
        await mockRehabApi(page);
        await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
        await settle(page);
        await shot(page, `input-empty-${vpName}-${lang}`);
        await a11y(page, 'input-empty');
      });

      test('input — populated with a long case', async ({ page }) => {
        await withLang(page, lang);
        await mockRehabApi(page);
        await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`, { waitUntil: 'domcontentloaded' });
        await page.locator('#composer-history').fill(LONG_CASE);
        await settle(page);
        await shot(page, `input-populated-${vpName}-${lang}`);
        await a11y(page, 'input-populated');
      });

      for (const [phase, step] of [
        ['1', 'assess_patient_context'],
        ['2', 'author_grounded_rehabilitation_plan'],
        ['3', 'verify_complete_artifact'],
      ] as const) {
        test(`progress — phase ${phase}`, async ({ page }) => {
          await withLang(page, lang);
          await mockRehabApi(page, { job: runningJob(step) });
          await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
          await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
          await settle(page);
          await shot(page, `progress-phase${phase}-${vpName}-${lang}`);
          await a11y(page, `progress-phase${phase}`);
        });
      }

      test('progress — clinical review required (held for the clinician)', async ({ page }) => {
        await withLang(page, lang);
        await mockRehabApi(page, { job: heldJob() });
        await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
        await expect(page.locator('[data-screen="progress"]')).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 60_000 });
        await settle(page);
        await shot(page, `progress-held-${vpName}-${lang}`);
        await a11y(page, 'progress-held');
      });

      test('progress — technical failure', async ({ page }) => {
        await withLang(page, lang);
        await mockRehabApi(page, { job: failedJob() });
        await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
        await expect(page.locator('[data-screen="progress"]')).toHaveAttribute('data-progression-state', 'technical_failure', { timeout: 60_000 });
        await settle(page);
        await shot(page, `progress-failure-${vpName}-${lang}`);
        await a11y(page, 'progress-failure');
      });

      test('plan — the generated rehabilitation plan', async ({ page }) => {
        await withLang(page, lang);
        await mockRehabApi(page, { job: planJob() });
        await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
        await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
        await settle(page);
        await expectWholeDocument(page);
        await shot(page, `plan-${vpName}-${lang}`);
        await a11y(page, 'plan');
      });
    });
  }
}

test.describe('motion and keyboard', () => {
  test.use({ viewport: VIEWPORTS.office, contextOptions: { reducedMotion: 'reduce' } });

  test('progress under reduced motion — no pulse, same content', async ({ page }) => {
    await withLang(page, 'en');
    await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan') });
    await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-screen="progress"]').waitFor({ state: 'visible', timeout: 60_000 });
    await settle(page);
    /* The breathing glyph was retired with the Align rebuild; the live mark is
       the dial's orbit, and the dial states the motion mode it read. */
    await expect(page.locator('[data-generation-dial]'), 'the dial must be still under prefers-reduced-motion').toHaveAttribute('data-motion', 'reduced');
    await shot(page, 'progress-phase2-reduced-motion-office-en');
  });

  test('the stage does not trap Tab: the way out is reachable by keyboard', async ({ page }) => {
    await withLang(page, 'en');
    await mockRehabApi(page, { job: heldJob() });
    await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-screen="progress"]')).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 60_000 });
    const back = page.getByText(/Return to review queue/i).first();
    await expect(back).toBeVisible();
    let reached = false;
    for (let i = 0; i < 12 && !reached; i += 1) {
      await page.keyboard.press('Tab');
      reached = await back.evaluate((el) => el === document.activeElement);
    }
    expect(reached, 'Tab never reached the control outside the stage').toBe(true);
  });
});

/* NATIVE CLINICAL PAYLOADS (board round 2, D19/D21): the plan body as the
   generator writes it for a Russian- or Uzbek-speaking patient, at the
   office width, under the matching interface and under the English one. */
test.describe('native-language plan bodies', () => {
  test.use({ viewport: VIEWPORTS.office });
  for (const [tag, ui, result] of [
    ['ru', 'ru', PLAN_RESULT_RU],
    ['ru', 'en', PLAN_RESULT_RU],
    ['uz', 'uz', PLAN_RESULT_UZ],
    ['uz', 'en', PLAN_RESULT_UZ],
  ] as const) {
    test(`plan body in ${tag} under a ${ui} interface`, async ({ page }) => {
      await withLang(page, ui);
      await mockRehabApi(page, { job: planJob({ result, output_language: tag }) });
      await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
      await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
      await settle(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
      await expectWholeDocument(page);
      await shot(page, `plan-native-${tag}-ui-${ui}-office`);
      await a11y(page, `plan-native-${tag}-${ui}`);
    });
  }
});

/* THE DECISION LOCATOR, UNMASKED. At the Chromebook width the review column is
   docked beside the plan (1260px and up) and holds the decision itself, so the
   floating jump bar is gone. The way to the decision when the plan opens is the
   review column's status card ("Go to decision"), which heads the pinned column;
   the chapter strip carries the same link once the doctor is reading. This is a
   viewport capture, so both are seen where a doctor sees them. */
test('the decision locator is on screen at the Chromebook width', async ({ page }) => {
  await page.setViewportSize(VIEWPORTS.chromebook);
  await withLang(page, 'en');
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
  await settle(page);
  /* Rebuilt review (9134b069): one decision section (#plan-decision) and one
     decision bar pinned to the pane's foot, which carries the way to it. */
  await expect(page.locator('#plan-decision')).toHaveCount(1);
  await expect(page.locator('[data-plan-decision-bar]')).toHaveCount(1);
  const locator = page.locator('[data-plan-decision-bar]');
  await expect(locator).toBeVisible();
  const box = await locator.boundingBox();
  expect(box, 'the locator must have a box').toBeTruthy();
  expect(box!.y + box!.height, 'the locator sits inside the viewport').toBeLessThanOrEqual(VIEWPORTS.chromebook.height + 1);
  await expect(page).toHaveScreenshot('plan-decision-locator-chromebook-en.png', { animations: 'disabled', caret: 'hide', mask: [page.locator('[data-rg-clock]'), page.locator('[datetime]')], maxDiffPixelRatio: 0.01 });
});
