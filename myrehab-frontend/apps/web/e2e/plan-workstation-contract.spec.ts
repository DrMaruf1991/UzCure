/* The generated plan as a review workstation — the contract, on real-shaped
 * payloads (fixtures/rehab-generation*.ts), at the three desktop sizes the
 * product supports and in all four interface languages.
 *
 * Each assertion names a defect measured live on staging.uzcure.com before
 * the redesign (build c73431bc, 2026-09-25): six KPI tiles; the attention
 * list inside a closed disclosure; no review column, the decision ~11,000px
 * below the top; timeline segments that could not be operated; a prescription
 * header that scrolled away; no way to narrow the exercises to the ones still
 * asking something. And two found while building it: the review column must
 * speak the reader's language while the plan document keeps the plan's, and a
 * detail quoted from the plan must carry the plan's language tag.
 */
import { expect, test, type Page } from '@playwright/test';

import { PLAN_JOB, PLAN_RESULT, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { present } from './support/present';
import { PLAN_RESULT_RU, PLAN_RESULT_UZ } from './fixtures/rehab-generation-native';

const VIEWPORTS = [
  { name: 'office', width: 1920, height: 1080 },
  { name: 'laptop', width: 1366, height: 768 },
  { name: 'chromebook', width: 1280, height: 720 },
] as const;
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Lang = (typeof LANGS)[number];

function jobFor(lang: Lang) {
  if (lang === 'ru') return planJob({ result: PLAN_RESULT_RU, output_language: 'ru' });
  if (lang === 'en') return planJob();
  /* The Cyrillic interface over a Latin-script plan is the case that proves
     the two language scopes are separate. */
  return planJob({ result: PLAN_RESULT_UZ, output_language: 'uz' });
}

async function openPlan(page: Page, lang: Lang, width: number, height: number) {
  await page.setViewportSize({ width, height });
  await page.addInitScript((l) => {
    try {
      localStorage.setItem('myrehab_lang', l);
      localStorage.setItem('uz.lang', l);
    } catch {
      /* private mode */
    }
  }, lang);
  await mockRehabApi(page, { job: jobFor(lang) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="plan"][data-plan-language-state], [data-screen="plan"]').first().waitFor({ state: 'visible', timeout: 90_000 });
  await page.locator('[data-plan-decision-bar]').waitFor({ state: 'attached', timeout: 30_000 });
  await page.evaluate(() => document.fonts.ready);
}

for (const vp of VIEWPORTS) {
  for (const lang of LANGS) {
    test(`workstation layout · ${vp.name} · ${lang}`, async ({ page }) => {
      await openPlan(page, lang, vp.width, vp.height);
      const m = await page.evaluate(() => {
        const q = (s: string) => document.querySelector<HTMLElement>(s);
        const inView = (el: Element | null) => {
          if (!el || !el.getClientRects().length) return false;
          const b = el.getBoundingClientRect();
          return b.top < innerHeight && b.bottom > 0 && b.left < innerWidth && b.right > 0;
        };
        const bar = q('[data-plan-decision-bar]');
        const clipped = [...document.querySelectorAll<HTMLElement>('[data-screen="plan"] *')]
          .filter((el) => {
            const cs = getComputedStyle(el);
            if (!/(hidden|clip)/.test(cs.overflowX) || el.closest('[hidden]') || cs.textOverflow === 'ellipsis') return false;
            /* Screen-reader-only text is a 1px box, not a clipped label. */
            if (el.getBoundingClientRect().width <= 1 && el.getBoundingClientRect().height <= 1) return false;
            if (!el.getClientRects().length || !el.textContent?.trim()) return false;
            return el.scrollWidth > el.clientWidth + 2 && el.children.length === 0;
          })
          .map((el) => `${el.tagName.toLowerCase()}.${String(el.className).split(' ')[0]}`);
        return {
          tiles: document.querySelectorAll('[data-screen="plan"] [data-plan-tile]').length,
          barInView: inView(bar),
          barCount: bar?.querySelector('[data-plan-bar-count]')?.textContent?.trim() ?? '',
          attentionInClosedDisclosure: !!q('#plan-attention')?.closest('details:not([open])'),
          decisionActionInView: inView(q('[data-plan-decision-bar] [data-bar-action]')),
          decisionInPanel: !!q('[data-plan-main] #plan-decision'),
          hscroll: document.documentElement.scrollWidth > innerWidth + 1,
          clipped,
        };
      });
      /* The owner's reference (2026-09-28): the plan's figures as one strip of at
         most six, and the decision bar, with what is still open, in view when
         the plan opens. */
      expect(m.tiles, 'one strip of at most six figures').toBeLessThanOrEqual(6);
      expect(m.barInView, 'the decision bar is visible when the plan opens').toBe(true);
      expect(m.barCount, 'the decision bar says what is still open').not.toBe('');
      expect(m.decisionActionInView, 'the decision is reachable when the plan opens').toBe(true);
      expect(m.attentionInClosedDisclosure, 'attention list never behind a closed disclosure').toBe(false);
      expect(m.decisionInPanel, 'the decision sits in the plan').toBe(true);
      expect(m.hscroll, 'no horizontal page scroll').toBe(false);
      expect(m.clipped, 'no clipped text').toEqual([]);
    });
  }
}

/* ONE INTERFACE LANGUAGE. Measured before this rule: with the plan in a
   language other than the interface's, 167–181 labels per screen (Print,
   Patient, every section title and column head) rendered in the plan's
   language beside the app's chrome in the reader's. Now every label follows
   the interface; only the plan's own clinical text keeps the plan's language,
   tagged as such. Run across interface/plan pairs that differ in script. */
for (const [ui, plan] of [['uz-Cyrl', 'uz'], ['ru', 'en'], ['en', 'ru'], ['uz', 'ru']] as const) {
  test(`every label follows the ${ui} interface over a ${plan} plan`, async ({ page }) => {
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.addInitScript((l) => {
      try {
        localStorage.setItem('myrehab_lang', l);
        localStorage.setItem('uz.lang', l);
      } catch {
        /* private mode */
      }
    }, ui);
    const result = plan === 'ru' ? PLAN_RESULT_RU : plan === 'uz' ? PLAN_RESULT_UZ : PLAN_RESULT;
    await mockRehabApi(page, { job: planJob({ result, output_language: plan }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-plan-decision-bar]').waitFor({ state: 'attached', timeout: 90_000 });
    const doc = page.locator('[data-screen="plan"]').first();
    await expect(doc).toHaveAttribute('lang', ui);
    await expect(doc).toHaveAttribute('data-plan-language', plan);
    const wrong = await page.evaluate((uiLang) => {
      const wantCyrillic = uiLang === 'ru' || uiLang === 'uz-Cyrl';
      const bad: string[] = [];
      const walker = document.createTreeWalker(document.querySelector('[data-screen="plan"]')!, NodeFilter.SHOW_TEXT);
      let node: Node | null;
      while ((node = walker.nextNode())) {
        const txt = (node.textContent ?? '').trim();
        const el = node.parentElement!;
        if (!txt || !el.getClientRects().length || el.closest('[hidden]')) continue;
        /* Screen-reader-only text is a 1px box: not read on screen. */
        if (el.getBoundingClientRect().width <= 1 && el.getBoundingClientRect().height <= 1) continue;
        /* The plan's own words carry the plan's tag; the patient's name and
           ID, and evidence grade letters, are data, not language. */
        if (el.closest('[lang]')?.getAttribute('lang') !== uiLang) continue;
        /* Names are data in no language; lang="" is text of unknown language (the doctor's own case sentences). */
        if (el.closest('[data-plan-patient], [translate="no"], [lang=""]') || /^[·\s]*[A-D]$/.test(txt)) continue;
        const latin = /[A-Za-z]/.test(txt), cyrillic = /[Ѐ-ӿ]/.test(txt);
        if (wantCyrillic ? latin && !cyrillic : cyrillic) bad.push(`${el.tagName.toLowerCase()}.${String(el.className).split(' ')[0]}: ${txt.slice(0, 60)}`);
      }
      return bad;
    }, ui);
    expect(wrong, 'interface text outside the interface language').toEqual([]);
    /* Clinical detail quoted in the rail carries the plan's tag. */
    const alertDetail = page.locator('#plan-attention [data-attention]').filter({ has: page.locator('a[href="#safety"]') }).locator('[data-attention-detail] [lang]');
    if (await alertDetail.count()) await expect(alertDetail.first()).toHaveAttribute('lang', plan);
  });
}

test('the timeline is the phase index: a segment moves to its phase', async ({ page }) => {
  await openPlan(page, 'en', 1366, 768);
  const segments = page.locator('[data-plan-timeline-bar] [data-phase-segment]');
  await present(segments, PLAN_RESULT.phases.length);
  await expect(segments).toHaveCount(PLAN_RESULT.phases.length);
  await segments.nth(2).click();
  await expect(page.locator('#plan-phase-2')).toBeInViewport();
  await expect(segments.nth(2)).toHaveAttribute('aria-current', 'step');
});

test('the prescription header stays in view and the filter narrows to what needs attention', async ({ page }) => {
  await openPlan(page, 'en', 1920, 1080);
  const th = page.locator('[data-exercise-head] [data-exercise-col]').first();
  await expect(th).toHaveCSS('position', 'sticky');
  const all = page.locator('[data-exercise-row]');
  const total = await present(all, 2);
  const label = page.locator('[data-exercise-filter] [data-choice-option="attention"]');
  const expected = Number((await label.innerText()).match(/(\d+)\s*$/)![1]);
  expect(expected).toBeGreaterThan(0);
  expect(expected).toBeLessThan(total);
  await label.click();
  await expect(page.locator('[data-exercise-row]:not([hidden])')).toHaveCount(expected);
  /* The guidance and safety are cells of the same row, so they hide with it. */
  await expect(page.locator('[data-exercise-row][hidden] [data-exercise-critical]:visible')).toHaveCount(0);
  await page.locator('[data-exercise-filter] [data-choice-option="all"]').click();
  await expect(page.locator('[data-exercise-row]:not([hidden])')).toHaveCount(total);
});

test('evidence opens on demand; the clinical sections open by default', async ({ page }) => {
  await openPlan(page, 'en', 1920, 1080);
  /* The clinical sections a doctor signs for start open, the safety section
     with them (9134b069, the rebuilt review: "the per-statement evidence and
     the change history open on demand"). */
  for (const id of ['overview', 'phases', 'meds', 'safety']) {
    await expect(page.locator(`#${id} [data-section-toggle]`)).toHaveAttribute('aria-expanded', 'true');
  }
  for (const id of ['claims', 'history']) {
    if (await page.locator(`#${id}`).count()) await expect(page.locator(`#${id} [data-section-toggle]`)).toHaveAttribute('aria-expanded', 'false');
  }
  /* The references section states its count in its head; its list is a plain
     <ul data-references> in the section body, and the section's own toggle is
     the one disclosure (8c863cd1, R6: no nested <details>). Its declared
     default is open: DEFAULT_CLOSED is claims and history only (9134b069). */
  if (await page.locator('#references').count()) {
    await expect(page.locator('#references [data-section-toggle]')).toHaveCount(1);
    await expect(page.locator('#references #references-body [data-references]')).toHaveCount(1);
    await expect(page.locator('#references [data-section-toggle]')).toHaveAttribute('aria-expanded', 'true');
    await expect(page.locator('#references [data-references] [data-reference]').first()).toBeVisible();
  }
});

test('the medication schedule names every medicine the plan schedules', async ({ page }) => {
  await openPlan(page, 'en', 1920, 1080);
  const names = await page.locator('#meds [data-med-name]').allInnerTexts();
  expect(names).toEqual(PLAN_RESULT.medication_schedule.map((m) => (m as { medication: string }).medication));
});

/* SILENT: a refused decision said why at the foot of the page, out of sight
   of the button in the review column that caused it. */
test('what the decision says back is read beside the decision', async ({ page }) => {
  await openPlan(page, 'en', 1366, 768);
  /* The reject submit is the decision bar's, and it submits the panel's
     reject form (form="plan-reject-form"; 9134b069, one reject control). */
  const reject = page.locator('[data-plan-decision-bar] [data-bar-action="reject"]');
  await expect(reject).toHaveAttribute('form', 'plan-reject-form');
  await expect(page.locator('#plan-decision form#plan-reject-form')).toHaveCount(1);
  await reject.click();
  const message = page.locator('#plan-review-message');
  await expect(message).not.toBeEmpty();
  await expect(page.locator('#plan-decision #plan-review-message')).toHaveCount(1);
  await expect(message).toBeInViewport();
});

/* SILENT: an open dose editor holds approval back; filtered out of view it
   would hold it back with nothing on screen saying why. */
test('a row being edited is never filtered out of view', async ({ page }) => {
  await openPlan(page, 'en', 1920, 1080);
  const quiet = page.locator('[data-exercise-row]').filter({ hasNot: page.locator('[data-exercise-adjusted], [data-state="missing"]') }).first();
  const path = await quiet.getAttribute('data-exercise-path');
  await quiet.getByRole('button', { name: 'Edit exercise' }).click();
  await expect(page.locator(`[data-exercise-path="${path}"] [data-dose-form]`)).toBeVisible();
  await page.locator('[data-exercise-filter] [data-choice-option="attention"]').click();
  await expect(page.locator(`[data-exercise-path="${path}"]`)).toBeVisible();
  await expect(page.locator(`[data-exercise-path="${path}"] [data-dose-form]`)).toBeVisible();
});

/* Measured on staging 3bc1a668 at 1280×720: when the plan opened, no way to the
   decision was on screen. The decision bar at the panel's foot carries the
   decision's own actions; one asks for what it still needs, where it is typed. */
for (const vp of VIEWPORTS) {
  test(`the way to the decision is on screen when the plan opens · ${vp.name}`, async ({ page }) => {
    await openPlan(page, 'en', vp.width, vp.height);
    const go = page.locator('[data-plan-decision-bar] [data-bar-action="reject"]');
    await expect(go).toBeInViewport();
    await go.click();
    await expect(page.locator('#rejection-reason')).toBeInViewport();
    await expect(page.locator('#rejection-reason')).toBeFocused();
  });
}
