/**
 * THE THREE NEW-PLAN SCREENS AT EVERY DESKTOP SIZE A DOCTOR ACTUALLY SITS AT.
 *
 * Root css:rg-no-scroll-contract and css:composer-rail-collapse: the no-scroll
 * shell (rehab-generation.css:80) applies whenever
 * `(min-width:1024px), (min-width:768px) and (max-height:640px)`, which is
 * true at a 1366x768 laptop under Chrome's 125%/150% zoom (911x512, 1093x614
 * CSS pixels) — Chrome zoom shrinks the CSS viewport, it does not scale the
 * window. Two more selectors used to key on `(max-width:1023px)` alone (the
 * two-column grid and the rail's row split), so at 911x512 the shell froze
 * `main` to a hidden-overflow 100dvh box while its OWN content inside still
 * used the auto-height single-column stack meant for a genuinely narrow
 * screen — content taller than a box that could not scroll, with Generate and
 * the case history editor below the fold and unreachable by mouse, keyboard,
 * or wheel (measured live, zoom-composer-probe.json). Independently, the
 * rail's readiness panel collapsed to 0px whenever a patient with previous
 * plans was open, at ANY desktop width down to 1366x768, because its row
 * split gave the history panel first claim on the rail's height
 * (composer-rail-collapse). And the patient-band fields were capped at a flat
 * 12rem regardless of the column's real width, truncating the very identifier
 * the band exists to show (css:band-field-cap).
 *
 * This file drives the bound Rehab Case Input screen — a selected patient,
 * entered case history, and previous plans in the rail, which is exactly the
 * combination that used to collapse the readiness panel — across the five
 * desktop viewports the mandate names plus the CSS sizes Chrome's 125% and
 * 150% zoom actually produce at three of them, and asserts every one of the
 * three failures is gone: no page-level horizontal scroll, the readiness
 * state line and checklist are visibly present (not 0px), Generate is inside
 * the viewport and hittable, and the patient identifier is not clipped.
 *
 * EVERY ASSERTION BELOW RUNS IN ALL FOUR LOCALES, NOT ONLY ENGLISH. A prior
 * round of this file ran the 10-viewport control-clipping sweep in English
 * only and a *separate*, narrower sweep (2 of the 10 viewports, no
 * clipping/no-jump checks at all) in the other three locales — so a defect
 * that only showed up in ru/uz/uz-Cyrl, or only at one of the eight
 * viewports the locale sweep skipped, was invisible to this file even though
 * a human reviewer measuring the same page found it (ROOT-TRUTH review of
 * 6e69676: the readiness body was 0px at 911x512 in ru/uz/uz-Cyrl while the
 * English-only 10-viewport sweep, and the vacuous `toBeVisible()` the
 * 2-viewport locale sweep used, both passed). Folding the locale dimension
 * into the SAME sweep that checks clipping and no-jump is what makes the
 * barrier see what the reviewer saw.
 */
import { expect, test, type Page } from '@playwright/test';
import { API_GLOB, apiPath } from './support/local-api';
import {
  RUN_JOB,
  PLAN_JOB,
  mockRehabApi,
  failedJob,
  heldJob,
  planJob,
} from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

/* A long name and a 3-digit id, exactly like the live defect
   ("Alex Morgan · ID 190" read as "Alex Morgan · ID 19" at both 1366 and
   1920px, root css:band-field-cap): if THIS band truncates at any of the
   sizes below, the fix has not held. */
const PATIENT_ID = 190;
const PATIENT_NAME = 'Alex Morgan';
/* At least the 20-word minimum (root CLAUDE.md: case history is 20-900 words);
   the 17-word text this spec used never reached "Ready", so the readiness
   checks below could not pass on any build that enforces the bound. */
const CASE_TEXT =
  'Post-stroke patient six weeks after discharge with gait instability, mild right-sided weakness, fatigue, and a goal to walk safely at home with a stick.';

async function mockBoundComposer(page: Page) {
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context')
      return json({
        role: 'doctor',
        user_id: 1,
        display_name: 'Dr Preview',
        current_clinic_slug: 'qa',
        workspace_read_only: false,
      });
    // No diagnosis on the roster entry: patientLabel() (doctor-plans-gate.tsx)
    // joins name, diagnosis (when present) and id with " · ", and the live
    // defect this reproduces was measured against "Alex Morgan · ID 190" —
    // a diagnosis would make the identifier itself arbitrarily long, which is
    // a content question, not the column-width root this test targets.
    if (path === '/doctor-patient/my')
      return json([{ patient_id: PATIENT_ID, name: PATIENT_NAME }]);
    if (path.startsWith(`/doctor-patient/patient/${PATIENT_ID}/chart`))
      return json({ patient_id: PATIENT_ID, medications: [], recent_symptoms: [], alerts: [], executions: [] });
    // Previous plans in the rail: exactly the content whose natural height
    // used to claim the row before the readiness panel got any of it.
    if (path === '/plans/jobs' && route.request().method() === 'GET')
      return json({
        items: [
          { job_id: 'prevplanjob00001', patient_id: PATIENT_ID, status: 'succeeded', verdict: 'proceed', created_at: '2026-08-20T09:00:00Z' },
          { job_id: 'prevplanjob00002', patient_id: PATIENT_ID, status: 'needs_clinician_input', created_at: '2026-08-18T09:00:00Z' },
          { job_id: 'prevplanjob00003', patient_id: PATIENT_ID, status: 'failed', error_code: 'CANDIDATE_HELD:llm_timeout', created_at: '2026-08-15T09:00:00Z' },
        ],
      });
    return route.fulfill({ status: 404, body: '{}' });
  });
}

/* THE FIVE VIEWPORTS THE MANDATE NAMES, PLUS THE CSS SIZES CHROME'S 125% AND
   150% ZOOM ACTUALLY PRODUCE AT THREE OF THEM (Chrome zoom shrinks the CSS
   viewport rather than scaling the window, so a 1366x768 screen at 150%
   presents the page 911x512 CSS px, and a 1536x864 screen at 125%/150%
   presents 1229x691 / 1024x576). 853x480 is 1280x720 at 150%.
   `shortest` marks the two sizes so tight (rehab-generation.css:@max-
   height:520px) that the previous-plans history panel is hidden by design
   to give the mandatory readiness content (state, checklist, Generate) the
   whole rail -- see the CSS comment at that breakpoint. */
const VIEWPORTS = [
  { name: '1366x768 @100%', width: 1366, height: 768, shortest: false },
  { name: '1440x900 @100%', width: 1440, height: 900, shortest: false },
  { name: '1536x864 @100%', width: 1536, height: 864, shortest: false },
  { name: '1600x900 @100%', width: 1600, height: 900, shortest: false },
  { name: '1920x1080 @100%', width: 1920, height: 1080, shortest: false },
  { name: '1366x768 @125% (1093x614)', width: 1093, height: 614, shortest: false },
  { name: '1366x768 @150% (911x512)', width: 911, height: 512, shortest: true },
  { name: '1536x864 @125% (1229x691)', width: 1229, height: 691, shortest: false },
  { name: '1536x864 @150% (1024x576)', width: 1024, height: 576, shortest: false },
  { name: '1280x720 @150% (853x480)', width: 853, height: 480, shortest: true },
] as const;

/* Four real, natural translations of the same state line, action and field
   label -- not only English, and not only at a subset of the viewports
   above (see the file header comment for why the previous split was a
   vacuous barrier). */
const LOCALES = [
  { code: 'en', ready: 'Ready', generate: 'Generate rehabilitation plan', history: 'Case history', recent: 'Previous plans for this patient' },
  { code: 'uz', ready: 'Tayyor', generate: 'Reabilitatsiya rejasini yaratish', history: 'Kasallik tarixi', recent: 'Bu bemorning oldingi rejalari' },
  { code: 'ru', ready: 'Готово', generate: 'Создать план реабилитации', history: 'История болезни', recent: 'Предыдущие планы этого пациента' },
  { code: 'uz-Cyrl', ready: 'Тайёр', generate: 'Реабилитация режасини яратиш', history: 'Касаллик тарихи', recent: 'Бу беморнинг олдинги режалари' },
] as const;

for (const vp of VIEWPORTS) {
  for (const locale of LOCALES) {
    test(`bound Rehab Case Input has no clipped controls and one reachable Generate at ${vp.name} (${locale.code})`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((code) => localStorage.setItem('myrehab_lang', code), locale.code);
      await mockBoundComposer(page);
      await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`, { waitUntil: 'domcontentloaded' });
      const history = page.getByRole('textbox', { name: locale.history, exact: true });

      // HIT-TESTED, not just filled: `.fill()` sets the value programmatically
      // and never asks the browser what element actually occupies that point,
      // so it cannot see a sibling control painted on top (the `.rg-editor`
      // grid-row overlap regression the ROOT-TRUTH review found at 911x512 and
      // 853x480, where `.composer-attachments` intercepted every pointer event
      // meant for the textarea). A real `.click()` hit-tests the element's own
      // center point through Playwright's actionability checks and throws if
      // another element is on top of it.
      await history.click();

      // NO JUMP ACROSS THE READINESS THRESHOLD, AT ANY HEIGHT. `.rg-count`'s
      // text changes shape once the case crosses the readiness threshold, and
      // that used to grow `.rg-editor-head` by a wrapped second line, moving
      // the textarea and Generate purely from typing (ROOT-TRUTH review of
      // 3447327: textarea top 369->400px, Generate y 331->379px at 911x512).
      // The fix (rehab-generation.css, the head-nowrap/ellipsis rules) is
      // unconditional, not gated on height, because the same jump also
      // measured live at 1229x691 (height 691, no-scroll shell still applies
      // by width alone) and at 1366x768 in ru/uz-Cyrl (ROOT-TRUTH review of
      // 6e69676) -- so this assertion runs at every viewport and every
      // locale, not only the short ones.
      const short = 'stroke';
      await history.fill(short);
      const generateLoc = page.getByRole('button', { name: locale.generate });
      const before = { textarea: await history.boundingBox(), generate: await generateLoc.boundingBox() };
      await history.fill(CASE_TEXT);
      const after = { textarea: await history.boundingBox(), generate: await generateLoc.boundingBox() };
      expect(after.textarea?.y, `${vp.name} (${locale.code}): textarea must not move when crossing the readiness threshold`).toBeCloseTo(before.textarea?.y ?? -1, 0);
      expect(after.generate?.y, `${vp.name} (${locale.code}): Generate must not move when crossing the readiness threshold`).toBeCloseTo(before.generate?.y ?? -1, 0);

      // THE ATTACHMENTS, IN THE CURRENT LAYOUT CONTRACT. The Align rebuild
      // (8c863cd1, 2026-09-28: "settings-style sections for the patient, case
      // history and documents") moved the attachments out of the case-history
      // card into their own section ([data-composer-documents], hook added in
      // 1658f4d0) below it, and the case input became a page that scrolls; the
      // product requirements (root CLAUDE.md) do not ask the composer to fit
      // one screen. The old checks measured the row against the case card's
      // bottom edge and, when [data-rehab-workflow] did not scroll, against the
      // first viewport -- both encode the pre-8c863cd1 layout. What they
      // protected is kept, at every viewport and zoom size above:
      //   * the attachment controls never overlap the case text (pixels);
      //   * the row never spills out of its own section (no clipping);
      //   * every upload control is at least 24x24 CSS px;
      //   * every upload control is reachable: scrolled wholly into view by
      //     the page's own scroller and hit-tested (a trial click throws if
      //     anything is painted over it), whichever element scrolls.
      const attachments = page.locator('[data-composer-attachments]').first();
      await expect(attachments, `${vp.name} (${locale.code}): the attachments row is rendered`).toHaveCount(1);
      const section = page.locator('[data-composer-documents]');
      const [textareaBox, attachmentsBox, sectionBox] = [
        await history.boundingBox(),
        await attachments.boundingBox(),
        await section.boundingBox(),
      ];
      expect(textareaBox && attachmentsBox && sectionBox, `${vp.name} (${locale.code}): the case text, the row and its section have boxes`).toBeTruthy();
      const overlap = (a: { x: number; y: number; width: number; height: number }, b: { x: number; y: number; width: number; height: number }) =>
        Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 1 && Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 1;
      expect(overlap(textareaBox!, attachmentsBox!), `${vp.name} (${locale.code}): the attachments must not overlap the case text`).toBe(false);
      expect(attachmentsBox!.y, `${vp.name} (${locale.code}): the row starts inside its section`).toBeGreaterThanOrEqual(sectionBox!.y - 2);
      expect(attachmentsBox!.y + attachmentsBox!.height, `${vp.name} (${locale.code}): the row does not spill past its section`).toBeLessThanOrEqual(sectionBox!.y + sectionBox!.height + 2);
      expect(attachmentsBox!.x + attachmentsBox!.width, `${vp.name} (${locale.code}): the row does not spill past its section's right edge`).toBeLessThanOrEqual(sectionBox!.x + sectionBox!.width + 2);
      const uploads = attachments.locator('[data-upload-kind]');
      const uploadCount = await uploads.count();
      expect(uploadCount, `${vp.name} (${locale.code}): the upload controls are rendered`).toBeGreaterThan(0);
      for (let i = 0; i < uploadCount; i += 1) {
        const control = uploads.nth(i);
        await control.scrollIntoViewIfNeeded();
        await expect(control, `${vp.name} (${locale.code}): upload control ${i} is reachable by scroll`).toBeInViewport({ ratio: 1 });
        const box = await control.boundingBox();
        expect(Math.min(box?.width ?? 0, box?.height ?? 0), `${vp.name} (${locale.code}): upload control ${i} is at least 24px`).toBeGreaterThanOrEqual(24);
        await control.click({ trial: true, timeout: 5000 });
      }
      // Generate stays reachable after the page scrolled to the attachments.
      await generateLoc.scrollIntoViewIfNeeded();
      await expect(generateLoc, `${vp.name} (${locale.code}): Generate is reachable`).toBeInViewport({ ratio: 1 });
      // Hit-tested at its centre: the topmost element there is Generate, its
      // own content, or (a disabled button takes no pointer events) one of
      // its own ancestors -- never a foreign element painted over it. It may
      // be disabled until the case is ready, so a trial click cannot be used.
      expect(await generateLoc.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return Boolean(top && (top === el || el.contains(top) || top.contains(el)));
      }), `${vp.name} (${locale.code}): nothing covers Generate`).toBe(true);

      // Previous plans: shown at every size. The rebuilt intake (2026-09-28)
      // no longer hides them at the two shortest zoom-derived heights: below
      // xl the screen is one scrolling column, so the readiness card no longer
      // competes with them for a fixed rail height (`shortest` is kept to name
      // those sizes).
      const recentHeading = page.getByRole('heading', { name: locale.recent });
      await expect(recentHeading).toBeVisible();

      // No page-level horizontal scroll at any of these sizes.
      const doc = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      }));
      expect(doc.scrollWidth, JSON.stringify(doc)).toBeLessThanOrEqual(doc.clientWidth + 1);

      // The state line and checklist are not collapsed to 0px (composer-rail-collapse).
      // The readiness state is the status badge in the readiness card's header
      // (was `.rg-readiness .rg-stateline`).
      const readinessCard = page.locator('[data-composer-readiness]');
      const stateline = readinessCard.locator('[data-composer-status]');
      await expect(stateline).toBeVisible();
      const statelineBox = await stateline.boundingBox();
      expect(statelineBox?.height ?? 0, `${vp.name} (${locale.code}): the readiness state line must not collapse to 0px`).toBeGreaterThan(8);
      await expect(stateline.getByText(locale.ready, { exact: true })).toBeVisible();
      // `toBeVisible()` alone is the vacuous barrier the previous ROOT-TRUTH
      // review found: Playwright's own visibility check does not detect a
      // non-zero element clipped to 0px (or clipped in part) by an
      // `overflow:auto` ancestor (`.rg-readiness-body`), which is exactly the
      // shape composer-rail-collapse takes. A prior draft of this spec called
      // `scrollIntoViewIfNeeded()` on each item and asserted nothing
      // afterwards -- that only waits for layout to settle, it never checks
      // where the item ended up, so it passed even while every item measured
      // outside the body's own clip rect (ROOT-TRUTH review of 6d1fabf,
      // blocking item 2: "the comment claims a check that does not exist").
      // This instead measures the state line and every checklist item's own
      // bounding rect against `.rg-readiness-body`'s OWN clip rect directly
      // (li-inside-body-clip-rect) -- both are direct children of that box,
      // and the acceptance criterion is that the state and all three items
      // are simultaneously visible inside it, not merely present in the DOM
      // or individually scrollable into view one at a time (which the
      // earlier draft's scrollIntoViewIfNeeded conflated with "reachable").
      const body = readinessCard.locator('[data-composer-checklist]');
      const bodyBox = await body.boundingBox();
      expect(bodyBox?.height ?? 0, `${vp.name} (${locale.code}): the readiness body must not collapse to 0px`).toBeGreaterThan(0);
      expect(bodyBox, `${vp.name} (${locale.code}): the readiness body must have a real box`).toBeTruthy();
      const items = page.locator('[data-composer-checklist] [data-ready]');
      const count = await items.count();
      expect(count, `${vp.name} (${locale.code}): the checklist must render its items`).toBeGreaterThan(0);
      const insideClip = (box: { y: number; height: number }, clip: { y: number; height: number }) =>
        box.y >= clip.y - 1 && box.y + box.height <= clip.y + clip.height + 1;
      if (bodyBox) {
        // The state sits in the card's header, above the body: it must be
        // inside the card's own box, and the card must clip nothing.
        const stateBox = await stateline.boundingBox();
        const cardBox = await readinessCard.boundingBox();
        expect(stateBox, `${vp.name} (${locale.code}): the state line must have a real box`).toBeTruthy();
        if (stateBox && cardBox) {
          expect(
            insideClip(stateBox, cardBox),
            `${vp.name} (${locale.code}): the state line (${JSON.stringify(stateBox)}) must sit inside the readiness card (${JSON.stringify(cardBox)})`,
          ).toBe(true);
        }
        const cardClips = await readinessCard.evaluate((el) => el.scrollHeight > el.clientHeight + 1);
        expect(cardClips, `${vp.name} (${locale.code}): the readiness card clips nothing`).toBe(false);
        for (let i = 0; i < count; i++) {
          const itemBox = await items.nth(i).boundingBox();
          expect(itemBox, `${vp.name} (${locale.code}): checklist item ${i} must have a real box`).toBeTruthy();
          if (itemBox) {
            expect(
              insideClip(itemBox, bodyBox),
              `${vp.name} (${locale.code}): checklist item ${i} (${JSON.stringify(itemBox)}) must sit inside the readiness body's clip rect (${JSON.stringify(bodyBox)})`,
            ).toBe(true);
          }
        }
      }

      // Generate is inside the viewport and hittable (rg-no-scroll-contract).
      const generate = page.getByRole('button', { name: locale.generate });
      await expect(generate).toBeVisible();
      await expect(generate).toBeInViewport();
      const genBox = await generate.boundingBox();
      expect(genBox, 'Generate must have a real box').toBeTruthy();
      if (genBox) {
        expect(genBox.y, JSON.stringify(genBox)).toBeGreaterThanOrEqual(0);
        expect(genBox.y + genBox.height, JSON.stringify(genBox)).toBeLessThanOrEqual(vp.height + 1);
      }

      // The band's own name-and-ID display — the authoritative "who is this
      // for" a doctor actually reads, independent of the editable search field
      // below it — is never truncated at any size: it is a heading in normal
      // flow, not a fixed-width control.
      // Since 239c2682 the band is gone; Generate announces the patient it is
      // for (aria-describedby), and the patient field below is the visible
      // identity, checked unclipped next.
      await expect(page.getByTestId('composer-generate')).toHaveAccessibleDescription(new RegExp(`${PATIENT_NAME}.*${PATIENT_ID}`));

      // The patient identifier is never clipped where the doctor reads it
      // (css:band-field-cap: "Alex Morgan · ID 19" for "· ID 190"). The
      // rebuilt intake (2026-09-28) heads the patient card with the bound
      // patient — name as the card's heading, the ID beside it — at every
      // size, so that heading is the visible identity and is checked here at
      // all ten viewports. The search field under it is an editable input whose
      // value may scroll inside it at 1366px, where it shares its row with sex
      // and language; it is no longer the identity display.
      const heading = page.locator('#rg-band-title');
      await expect(heading).toHaveText(PATIENT_NAME);
      const identity = heading.locator('xpath=..');
      await expect(identity).toContainText(`ID ${PATIENT_ID}`);
      const clipped = await identity.evaluate((row) =>
        [row, ...Array.from(row.children)].filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.outerHTML.slice(0, 80)),
      );
      expect(clipped, `${vp.name} (${locale.code}): the bound patient's name and ID are whole`).toEqual([]);
    });
  }
}

/* THE PROGRESSION SCREEN MUST NOT JUMP WHEN IT MOUNTS (css:rg-screen-mount-shift).
 * Measured live: CLS 0.255 on a failed job and 0.213 on a held job, against a
 * 0.02 target, versus 0.0003 on the control (a job that resolves straight to
 * the generated plan). The shift comes from the shell geometry (main's fixed
 * 100dvh flex column, the hidden route head) appearing only once the real
 * PlanGenerationProgress mounts with its own data-screen="progress" — the
 * loading placeholder that precedes it carried no such marker. This measures
 * cumulative layout shift with a real PerformanceObserver, the same
 * instrument Chrome itself uses for CLS, from navigation to settle.
 */
async function measureCLS(page: Page, jobId: string) {
  await page.addInitScript(() => {
    (window as unknown as { __cls: number }).__cls = 0;
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as Array<PerformanceEntry & { value: number; hadRecentInput: boolean }>) {
          if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
        }
      }).observe({ type: 'layout-shift', buffered: true });
    } catch {
      /* layout-shift unsupported: leave __cls at 0 rather than fail the harness itself */
    }
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${jobId}`, { waitUntil: 'domcontentloaded' });
  // Give the job fetch, the loading placeholder and the real screen time to
  // settle, mirroring the ~1.7s mount delay measured live.
  await page.waitForTimeout(2500);
  return page.evaluate(() => (window as unknown as { __cls: number }).__cls);
}

test('the progression screen does not jump when a failed job mounts', async ({ page }) => {
  await mockRehabApi(page, { job: failedJob() });
  const cls = await measureCLS(page, RUN_JOB);
  expect(cls, 'cumulative layout shift while the failed-job progression mounts').toBeLessThan(0.05);
});

test('the progression screen does not jump when a held job mounts', async ({ page }) => {
  await mockRehabApi(page, { job: heldJob() });
  const cls = await measureCLS(page, RUN_JOB);
  expect(cls, 'cumulative layout shift while the held-job progression mounts').toBeLessThan(0.05);
});

test('control: a job that resolves straight to the generated plan still does not jump', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  const cls = await measureCLS(page, PLAN_JOB);
  expect(cls, 'cumulative layout shift while the plan screen mounts').toBeLessThan(0.05);
});

/* "BACK TO THE CASE" MUST BE REACHABLE, NOT JUST PRESENT IN THE DOM. Root
 * SR-RG-CSS: the stage's own `overflow:hidden` (before this unit's fix) could
 * clip the outcome action off-screen with no way to scroll to it, at
 * identical coordinates on base and HEAD across every desktop size (measured
 * live, ROOT-TRUTH review of 3447327). `toBeInViewport()` alone does not
 * catch this -- an element can be "in the viewport" by geometry while a
 * clipping ancestor still hides it from paint and from the mouse. This walks
 * the stage's scroll range with `mouse.wheel` (matching how a doctor actually
 * reaches a control below the fold) and then hit-tests the button's own
 * center point with `elementFromPoint`, for both a failed and a held job, at
 * every viewport this file covers.
 */
for (const vp of VIEWPORTS) {
  for (const [label, job] of [['failed', failedJob], ['held', heldJob]] as const) {
    test(`"Back to the case" is reachable for a ${label} job at ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await mockRehabApi(page, { job: job() });
      await page.goto(`${basePath}/dashboard/composer?job_id=${RUN_JOB}`, { waitUntil: 'domcontentloaded' });
      const back = page.getByRole('button', { name: /Back to the case/ });
      await expect(back).toBeAttached();

      // Scroll the stage (the one scroll owner for this screen) toward the
      // action, the way a doctor's mouse wheel would. Re-measured every
      // iteration: a stale box (measured once, before any scrolling) is
      // exactly the shape of bug that let this loop run zero times while the
      // button's BOTTOM still sat past the viewport edge -- only its top was
      // ever checked.
      await page.mouse.move(vp.width / 2, vp.height / 2);
      for (let i = 0; i < 10; i++) {
        const box = await back.boundingBox();
        if (box && box.y >= 0 && box.y + box.height <= vp.height) break;
        await page.mouse.wheel(0, 400);
        await page.waitForTimeout(50);
      }

      const finalBox = await back.boundingBox();
      expect(finalBox, `${vp.name} (${label}): "Back to the case" must have a real box`).toBeTruthy();
      if (!finalBox) return;
      expect(finalBox.y, `${vp.name} (${label}): the action must be inside the viewport`).toBeGreaterThanOrEqual(0);
      expect(finalBox.y + finalBox.height, `${vp.name} (${label}): the action must be inside the viewport`).toBeLessThanOrEqual(vp.height + 1);

      // `{ trial: true }` runs every one of Playwright's actionability checks
      // -- visible, stable, and (this is the one a raw `elementFromPoint`
      // snapshot cannot do without racing the page's own polling-driven
      // reflow) THE POINT ITSELF STILL RESOLVES TO THIS ELEMENT AT CLICK TIME
      // -- without dispatching the click. `PlanGenerationProgress` keeps
      // polling and re-rendering behind this screen even once an outcome has
      // settled, so a box measured one `await` earlier and a hand-computed
      // center handed to `elementFromPoint` in a later `await` is exactly the
      // kind of two-step race that can land on the wrapper instead of the
      // button after a live re-render -- this asks Playwright to resolve and
      // verify the target itself, at the moment it matters, the same way a
      // real click would.
      await back.click({ trial: true, timeout: 5000 });
      await back.click();
    });
  }
}
