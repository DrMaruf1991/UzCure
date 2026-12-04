import { expect, test } from '@playwright/test';
import { API_GLOB, apiPath } from './support/local-api';
import { present } from './support/present';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
/* Matched by PATH, not by origin.
   `process.env.NEXT_PUBLIC_API_BASE_URL` is read by the dev server out of
   .env.local and is not in the Playwright process, so this file's route
   patterns computed `?? 'https://api.uzcure.com/api'` for themselves and bound
   to that origin.

   A CORRECTION, because the sentence this replaces — "with the variable unset
   every one of these six tests fails on the first heading" — is false as a
   general claim and a false measured claim in a spec is the defect this suite
   was audited for. Which mode is run decides:

     npm run test:e2e (no PLAYWRIGHT_BASE_URL)  playwright.config.ts:7 computes
       the SAME api.uzcure.com fallback and passes it into the webServer build
       env (:21), so the built client and the old pattern resolve to one origin
       and every mock fires. These tests were NOT dead there.
     PLAYWRIGHT_BASE_URL against a hand-started dev server  the build comes from
       .env.local (NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api) and the
       spec still patterns on api.uzcure.com. Measured against localhost:3000
       with that pattern: `routesMatched: 0`, the page calls
       http://localhost:8000/api/auth/session-context for real, and renders
       "Sign in to continue." with the heading absent.

   Matching the path is correct under both, which is what a contract test about
   failure states needs. */

async function mockComposerApi(
  page: import('@playwright/test').Page,
  jobs: Array<Record<string, unknown>> = [
    {
      job_id: 'stablelayoutjob01',
      patient_id: 42,
      status: 'succeeded',
      verdict: 'proceed',
      created_at: '2026-08-25T00:00:00.000Z'
    }
  ]
) {
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(body)
      });

    if (path === '/auth/session-context')
      return json({
        role: 'doctor',
        user_id: 1,
        display_name: 'Dr Preview',
        current_clinic_slug: 'qa',
        workspace_read_only: false
      });
    if (path === '/doctor-patient/my')
      return json([
        {
          patient_id: 42,
          name: 'Dilshod Karimov',
          diagnosis: 'Post-stroke gait rehabilitation'
        },
        {
          patient_id: 43,
          name: 'Malika Saidova',
          diagnosis: 'Total knee replacement recovery'
        }
      ]);
    if (path === '/plans/jobs')
      return json({
        items: jobs
      });

    return route.fulfill({ status: 404, body: '{}' });
  });
}

test('failed generation remains actionable after refresh', async ({ page }) => {
  await mockComposerApi(page, [
    {
      job_id: 'safetyblockedjob01',
      patient_id: 42,
      status: 'failed',
      progress_step: 'assess_patient_context',
      error_code: 'SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required',
      error_message: 'Clinical safety review is required before rehabilitation generation.',
      created_at: '2026-08-28T00:00:00.000Z'
    }
  ]);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');

  await expect(
    page.getByRole('alert').filter({
      hasText: 'This case requires immediate clinical review before rehabilitation planning can continue.'
    })
  ).toBeVisible();
  await expect(page.getByRole('link', { name: 'Resolve the clinical hold' })).toHaveAttribute(
    'href',
    /job_id=safetyblockedjob01/
  );
});

test('a held run is explained inside the progression and goes back to the same patient case', async ({ page }) => {
  let resumeAttempted = false;
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context')
      return json({
        role: 'doctor',
        user_id: 1,
        display_name: 'Dr Preview',
        current_clinic_slug: 'qa',
        workspace_read_only: false,
      });
    if (path === '/plans/jobs/contextreviewjob01' && route.request().method() === 'GET')
      return json({
        job_id: 'contextreviewjob01',
        status: 'needs_clinician_input',
        progress_step: 'clinical_context_review',
        patient_id: 181,
        verdict: 'insufficient_information',
        is_actionable: false,
        escalation_level: 'escalated',
        escalation_reasons: [{ code: 'claim_unverified' }],
        result: {
          artifact_type: 'clinical_context_assessment',
          planning_timeframe: 'unclear',
          context_as_of: null,
          generation_context_usable: false,
          clinical_data_conflicts: [
            'Admission BP 200/110 and discharge BP 130/80 belong to different times',
          ],
          required_clinician_inputs: [
            'Confirm the intended rehabilitation baseline date',
            'Record current blood pressure and rhythm',
          ],
        },
        created_at: '2026-08-28T00:00:00.000Z',
      });
    /* The reconciliation endpoint launched a second full paid generation from
       a fourth screen (production jobs cedd73ec → 80cd759c, 2026-09-05). No
       screen may call it any more. */
    if (path.endsWith('/resolve-context')) {
      resumeAttempted = true;
      return json({ job_id: 'resumedgeneration01', status: 'queued' }, 202);
    }
    return route.fulfill({ status: 404, body: '{}' });
  });

  await page.goto(`${basePath}/dashboard/composer?job_id=contextreviewjob01`, {
    waitUntil: 'domcontentloaded',
  });
  // The hold is stated by the progression itself — no reconciliation page.
  const dialog = page.locator('[data-screen="progress"]');
  await expect(dialog).toHaveAttribute('data-progression-state', 'clinical_review_required');
  await expect(page.getByRole('heading', { name: 'Clinical context needs reconciliation' })).toHaveCount(0);
  // The pipeline's own reason, in words, and the assessment's sentences verbatim.
  await expect(dialog).toContainText('Independent verification could not confirm part of the draft');
  await expect(page.getByText('Admission BP 200/110 and discharge BP 130/80 belong to different times')).toBeVisible();
  await expect(page.getByText('Record current blood pressure and rhythm')).toBeVisible();
  // No form, no resume, no second paid generation.
  await expect(page.getByRole('button', { name: 'Resume evidence-grounded generation' })).toHaveCount(0);
  expect(resumeAttempted).toBe(false);

  // The only way onward is back to the case input, for the same patient.
  await page.getByRole('button', { name: 'Back to the case' }).click();
  // It names the stopped job, so the case input restores the submitted case
  // text instead of asking the doctor to type it again (a35d7ef4).
  await expect(page).toHaveURL(/\/dashboard\/composer\?patient_id=181&source_job_id=contextreviewjob01$/);
  expect(resumeAttempted).toBe(false);
});

for (const size of [
  { name: 'office desktop', width: 1440, height: 900 },
  { name: 'laptop', width: 1366, height: 768 },
  { name: 'small laptop', width: 1024, height: 820 },
  { name: 'short Chrome laptop', width: 1280, height: 617 }
] as const) {
  test(`composer input screen stays stable on ${size.name}`, async ({ page }) => {
    await page.setViewportSize({ width: size.width, height: size.height });
    await mockComposerApi(page);
    await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });

    await expect(page.getByRole('heading', { name: 'Create a rehabilitation plan' })).toBeVisible();
    await expect(page.getByText('New rehabilitation plan')).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'Previous plans for this patient' })).toHaveCount(0);
    const emptyStateMetrics = await page.evaluate(() => {
      const textarea = document.querySelector('#composer-history')?.getBoundingClientRect();
      const topbar = document.querySelector('[data-workspace-topbar]')?.getBoundingClientRect();
      const main = document.querySelector('main')?.getBoundingClientRect();
      const first = Array.from(document.querySelectorAll('main *'))
        .map((element) => {
          const rect = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          return { rect, style };
        })
        .filter(({ rect, style }) => rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden')
        .map(({ rect }) => rect)
        .sort((a, b) => a.top - b.top)[0];
      return {
        scrollHeight: document.documentElement.scrollHeight,
        clientHeight: document.documentElement.clientHeight,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
        textareaHeight: Math.round(textarea?.height ?? 0),
        /* Before a patient is bound nothing can be uploaded: the documents area
           is drawn disabled (the rebuilt intake's placeholder, 8c863cd1), so no
           live file input and no enabled upload button exists. */
        attachmentControls: document.querySelectorAll('[data-composer-attachments] [type="file"], [data-composer-attachments] [data-upload-kind]:not([disabled])').length,
        topbarHeight: Math.round(topbar?.height ?? 0),
        topbarWidth: Math.round(topbar?.width ?? 0),
        topbarPosition: topbar ? getComputedStyle(document.querySelector('[data-workspace-topbar]')!).position : '',
        topbarBottom: Math.round(topbar?.bottom ?? 0),
        mainTop: Math.round(main?.top ?? 0),
        topGap: Math.round(first && main ? first.top - main.top : 999),
        generateBottom: Math.round(document.querySelector('[data-testid="composer-generate"]')?.getBoundingClientRect().bottom ?? 9999),
        viewportHeight: window.innerHeight
      };
    });
    /* The screen may scroll — the editor is a real composition surface now —
       but it never scrolls sideways, and the editor is never a slit. */
    expect(emptyStateMetrics.scrollWidth, JSON.stringify(emptyStateMetrics)).toBeLessThanOrEqual(
      emptyStateMetrics.clientWidth
    );
    /* The floor is the editor's own CSS minimum (12rem = 192px). This read 200,
       a number that held at 1280x617 only because the editor's surroundings were
       a 22rem guess: measured on 95445d5d the editor was 208px and ran to 608px,
       past the 22rem estimate. With the furniture measured the editor sits at its
       192px floor here. Before a patient is chosen at 1280x617 the shell (57px),
       the band (244px) and the whole readiness checklist (360px, asserted below
       to be wholly visible) do not fit a 617px viewport together, so the page
       scrolls to Generate exactly as it did on 95445d5d (Generate 588-632px on
       both builds); FINAL LAY-004 prefers that reachable scroll to a clipped
       checklist. */
    /* The rebuilt intake (2026-09-28): below xl the editor keeps its 12 rows;
       from xl it takes what the column leaves, down to its 6rem floor. */
    const editorFloor = size.width >= 1280 ? 96 : 192;
    expect(emptyStateMetrics.textareaHeight, JSON.stringify(emptyStateMetrics)).toBeGreaterThanOrEqual(editorFloor);
    expect(emptyStateMetrics.attachmentControls, JSON.stringify(emptyStateMetrics)).toBe(0);
    if (size.width >= 1024) {
      /* The persistent session chrome (DD-22-r01: one shell geometry on every
         route) is a sticky header in the page flow. The composer never sits
         under it. This replaced a 2026-08-26
         assertion that the header float as a <=300px absolute pill. */
      expect(emptyStateMetrics.topbarPosition, JSON.stringify(emptyStateMetrics)).toBe('sticky');
      expect(emptyStateMetrics.mainTop, JSON.stringify(emptyStateMetrics)).toBeGreaterThanOrEqual(emptyStateMetrics.topbarBottom);
      expect(emptyStateMetrics.topGap, JSON.stringify(emptyStateMetrics)).toBeLessThanOrEqual(24);
    }
    /* Readiness is what the doctor came for: before a patient is chosen the rail
       has no previous-plans panel, so nothing may take readiness's height and
       every checklist item sits wholly inside its body. The rail used to reserve
       30% for that absent panel and cut the third item (2px on main, 42px with
       the persistent header, 1366x768). */
    await present(page.locator('[data-composer-checklist] [data-ready]'), 3);
    const readiness = await page.evaluate(() => {
      const body = document.querySelector('[data-composer-checklist]')!.getBoundingClientRect();
      const items = [...document.querySelectorAll('[data-composer-checklist] [data-ready]')].map((li) => li.getBoundingClientRect());
      return { items: items.length, inside: items.filter((r) => r.top >= body.top - 1 && r.bottom <= body.bottom + 1).length, body: Math.round(body.height), history: document.querySelectorAll('[data-rail-history]').length };
    });
    expect(readiness.history, JSON.stringify(readiness)).toBe(0);
    expect(readiness.items, JSON.stringify(readiness)).toBeGreaterThanOrEqual(3);
    expect(readiness.inside, JSON.stringify(readiness)).toBe(readiness.items);
    await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
    await expect(page.locator('main a[href*="patient-chart?patient_id=42"]')).toBeVisible();
    await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('Malika Saidova');
    await expect(page.locator('main a[href*="patient-chart?patient_id=43"]')).toBeVisible();
    await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
    // At least 20 words: the case history is 20 to 900 words (a2d0b065).
    await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(
      'Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs; walks 20 m with a frame, one near-fall last week, goal: climb the home stairs safely.'
    );
    await expect(page.getByRole('heading', { name: 'Previous plans for this patient' })).toBeVisible();

    // Live RED: a replacement case still displayed "history was cleared".
    await expect(page.locator('#composer-message')).not.toContainText('case history was cleared');

    const metrics = await page.evaluate(() => {
      const rect = (selector: string) => {
        const element = document.querySelector(selector);
        if (!element) throw new Error(`Missing selector ${selector}`);
        const box = element.getBoundingClientRect();
        return {
          left: Math.round(box.left),
          top: Math.round(box.top),
          width: Math.round(box.width),
          height: Math.round(box.height),
          bottom: Math.round(box.bottom)
        };
      };
      const action = rect('[data-screen="input"] [data-testid="composer-generate"]');
      const textarea = rect('#composer-history');
      /* The rail beside the case column (patient card + editor); below xl the
         rail is display:contents and its cards join the column. */
      const rail = rect('[data-screen="input"] [data-composer-rail]');
      /* The panel: the case column (patient, case, documents) with the pinned footer. */
      const main = rect('[data-screen="input"] > div:has([data-composer-editor])');
      const target = rect('#composer-generate-target');
      return {
        action,
        target,
        textarea,
        main,
        rail,
        viewportHeight: window.innerHeight,
        viewportWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth
      };
    });

    expect(metrics.scrollWidth, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.clientWidth);
    /* 192px is the editor's CSS floor (12rem); see the empty-state note above.
       With a patient bound at 1280x617 the measured furniture includes the
       attachments row the 22rem guess left out, so the editor is 192px (was
       208px ending at 571px with its attachments row past the fold) and the
       action is still asserted on the first screen below. */
    expect(metrics.textarea.height, JSON.stringify(metrics)).toBeGreaterThanOrEqual(editorFloor);
    /* Generate and whom it is for are on the first screen at every size: in
       the rail from xl, pinned to the viewport's bottom below it. */
    expect(metrics.action.top, JSON.stringify(metrics)).toBeGreaterThanOrEqual(0);
    expect(metrics.action.bottom, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.viewportHeight);
    expect(metrics.target.bottom, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.viewportHeight);
    if (size.width >= 1280) {
      /* Two columns from xl (1280px): the rail stands beside the case column,
         one height with it — on its LEFT, where the Align UI frame puts the
         stepper and what the screen keeps beside its work (8c863cd1,
         composer-shell.tsx). Below xl the screen is one column (the rebuilt
         intake, 2026-09-28), so 1024 and the old 1180 two-column case are
         covered by the first-screen assertions above. */
      expect(metrics.rail.left + metrics.rail.width, JSON.stringify(metrics)).toBeLessThanOrEqual(metrics.main.left);
      expect(metrics.rail.width, JSON.stringify(metrics)).toBeGreaterThan(0);
      expect(metrics.rail.top, JSON.stringify(metrics)).toBe(metrics.main.top);
      expect(Math.abs(metrics.rail.height - metrics.main.height), JSON.stringify(metrics)).toBeLessThanOrEqual(1);
    }
    /* Readiness is a named region in the rail, its state the badge in its head
       (the rebuilt intake, 8c863cd1). */
    await expect(page.getByRole('region', { name: 'Readiness' })).toBeVisible();
    await expect(page.locator('[data-composer-readiness] [data-composer-status]').getByText('Ready', { exact: true })).toBeVisible();
    await expect(page.getByText('Case history entered', { exact: true })).toBeVisible();
    await expect(page.getByText('Case history sufficient', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeEnabled();
  });
}

/**
 * A CORRECTION, AND THEN AN ORDINARY ARRIVAL FOR THE OTHER PATIENT.
 *
 * This screen writes the selected patient into the address bar with
 * router.replace and reads it back out of useSearchParams. The first version of
 * this test drove the correction gesture alone — select 42, mis-select Malika,
 * correct back to 42 — under a docblock calling it a deterministic race. It is
 * not a race at all. Instrumenting history.replaceState on the pre-fix
 * component and driving that exact gesture gives ONE write,
 * `["/dashboard/composer?patient_id=42"]`, batched or one selection per task:
 * the router coalesces. So the test passed on the component it was cited as
 * guarding, 9 runs out of 9, and its assertions below the gesture were
 * describing a screen that had never been raced.
 *
 * What the gesture really leaves behind is a queue of writes the router never
 * performed, and THAT is falsifiable. With one queue entry per effect run,
 * three runs queue [42,43,42] while a single navigation lands; the echo
 * consumes the first entry and 43 stays in the residue. The next ordinary
 * arrival for patient 43 — the patient chart's "Create revised plan" link, or
 * the back button — is then read as that echo and thrown away. Measured on the
 * unfixed component: `read requested=43 selected=42 queue=[43,42] echoIndex=0`,
 * followed by `replaceState ?patient_id=42`, leaving the address bar back on 42
 * and the action reading "For Dilshod Karimov · ID 42" after the doctor had
 * navigated to Malika Saidova. Wrong patient, silently.
 *
 * So the gesture stays — a correction is the most ordinary thing done on this
 * screen and the typed case must survive it — and the arrival AFTER it is the
 * assertion that can fail.
 */
test('a corrected mis-selection keeps the case, and does not swallow the next arrival', async ({
  page
}) => {
  await mockComposerApi(page, []);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Create a rehabilitation plan' })).toBeVisible();

  // At least 20 words: the case history is 20 to 900 words (a2d0b065).
  const CASE =
    'Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs; walks 20 m with a frame, one near-fall last week, goal: climb the home stairs safely.';

  await page.evaluate((caseText) => {
    const type = (element: HTMLInputElement | HTMLTextAreaElement, value: string) => {
      const proto =
        element instanceof HTMLTextAreaElement
          ? window.HTMLTextAreaElement.prototype
          : window.HTMLInputElement.prototype;
      // React installs its own value setter on the instance; the prototype one
      // is what makes the element report a changed value to React's onChange.
      Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(element, value);
      element.dispatchEvent(new Event('input', { bubbles: true }));
    };
    const patient = document.querySelector('#composer-patient') as HTMLInputElement;
    const history = document.querySelector('#composer-history') as HTMLTextAreaElement;
    type(patient, '42');
    type(patient, 'Malika Saidova');
    type(patient, '42');
    type(history, caseText);
  }, CASE);

  // Let the address bar catch up with every write that is out.
  await expect.poll(() => new URL(page.url()).searchParams.get('patient_id')).toBe('42');
  await page.waitForTimeout(1500);

  await expect(page.getByText('For Dilshod Karimov · ID 42', { exact: true })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Case history', exact: true })).toHaveValue(CASE);
  await expect(page.locator('[data-composer-readiness] [data-composer-status]').getByText('Ready', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeEnabled();

  // The arrival the residue of that gesture used to eat.
  await page.evaluate(() => {
    window.history.pushState({}, '', '/dashboard/composer?patient_id=43');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });

  await expect(page.getByText('For Malika Saidova · ID 43', { exact: true })).toBeVisible();
  // Sampled, because the swallow is a WRITE BACK: the screen can show the new
  // patient for a frame and then be corrected onto the old one.
  const seen = new Set<string>();
  for (let i = 0; i < 15; i += 1) {
    await page.waitForTimeout(100);
    seen.add(new URL(page.url()).searchParams.get('patient_id') ?? 'none');
    seen.add(
      (await page.locator('#composer-generate-target').textContent())?.includes('ID 43')
        ? 'bound:43'
        : 'bound:other'
    );
  }
  expect([...seen].sort(), 'the arrival must hold').toEqual(['43', 'bound:43']);
});

/**
 * THE SAME LOOP, ENTERED DETERMINISTICALLY, AND WHAT IT ACTUALLY COSTS.
 *
 * A single ordinary navigation to another patient — the "Create revised plan"
 * link on the patient chart, or the back button — is enough on its own, and the
 * result is not one lost reset: it is a PERMANENT oscillation. Captured from
 * the pre-fix component with the reader and the router logged:
 *
 *   2241ms  --- external nav to 43
 *   2307ms  [reader] requested=43 last=42 selected=42   -> selects 43
 *   2445ms  NAV ?patient_id=42                          <- the writer, which
 *   2450ms  [reader] requested=42 last=43 selected=43      ran in the same
 *   2611ms  NAV ?patient_id=43                             flush with the OLD
 *   2618ms  [reader] requested=43 last=42 selected=42      selection
 *   ... and so on, every ~170ms, for as long as the page is open.
 *
 * The writer effect is declared above the reader and runs first, so it sees the
 * new URL beside the previous selection and "corrects" the address bar back;
 * the reader then reads that correction as an instruction and puts the previous
 * patient back. Each half fires the patient-change reset, so the screen wipes
 * the case history several times a second and the bound patient is whichever
 * one the render happened to catch. `toBeVisible()` polls, so it passes on
 * either half of the flip — which is why nothing caught this.
 *
 * The assertion therefore has to be SETTLING, not arrival.
 */
test('arriving for another patient selects that patient once, and then settles', async ({
  page
}) => {
  await mockComposerApi(page, []);
  await page.goto(`${basePath}/dashboard/composer?patient_id=42`, {
    waitUntil: 'domcontentloaded'
  });
  await expect(page.getByText('For Dilshod Karimov · ID 42', { exact: true })).toBeVisible();

  await page.evaluate(() => {
    window.history.pushState({}, '', '/dashboard/composer?patient_id=43');
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await expect(page.getByText('For Malika Saidova · ID 43', { exact: true })).toBeVisible();

  // Sampled rather than asserted once: an oscillation is invisible to a single
  // look, and this is the whole difference between honouring a navigation and
  // fighting one.
  const seen = new Set<string>();
  for (let i = 0; i < 20; i += 1) {
    await page.waitForTimeout(100);
    seen.add(new URL(page.url()).searchParams.get('patient_id') ?? 'none');
  }
  expect([...seen].sort(), 'the address bar must stop moving').toEqual(['43']);

  /* And a case written after arriving survives. The arrival itself IS a patient
     change, so the screen correctly says it cleared the previous case; what it
     must not do is go on clearing the new one. */
  const CASE = 'Total knee replacement, day 12, flexion 85 degrees, walking with one stick.';
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);
  await page.waitForTimeout(1500);
  await expect(page.getByRole('textbox', { name: 'Case history', exact: true })).toHaveValue(CASE);
  await expect(page.getByText('For Malika Saidova · ID 43', { exact: true })).toBeVisible();
});
