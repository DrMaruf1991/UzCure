/* The Generated Plan screen's STRUCTURE, asserted where a doctor meets it.
 *
 * `check-plan-leaf-coverage.mjs` proves the plan's fields are reachable and
 * `plan-clinical-fields.spec.ts` proves four of them are painted. Neither can
 * see the shape of the document, and the shape was where the defects were.
 * Measured in real Chrome at 1440px before this spec existed:
 *
 *   three sticky surfaces at the top edge, two of them chapter strips listing
 *     the same eight sections — every chapter name on screen three times, and
 *     the lower strip painted underneath the app bar because both resolve to
 *     top 0 and the bar is taller and higher in the stack;
 *   182px of empty white between the phase-plan card and the review banner,
 *     which was those two strips' reserved flow space standing empty;
 *   four coloured pills on every exercise row — "1 contraindication",
 *     "2 to check", "1 to monitor", "5 guidance notes" — identical on all four
 *     rows, so a contraindication read as one more count;
 *   two of the three media states rendering the same empty cell, so a movement
 *     that needs no demonstration looked exactly like one whose demonstration
 *     is missing;
 *   two sticky footers, the plan's own status strip pinned over the gate's
 *     decision bar.
 *
 * Every assertion below is one of those, in all four delivered languages,
 * against the real screen with the job response intercepted.
 *
 * READ WHAT IS PAINTED, NOT WHAT IS PARSED. This file captured the page as
 * `document.body.textContent`, which walks `display:none` subtrees. Every
 * exercise row lives inside an accordion body that renders its children and
 * hides them with `hidden`, which Tailwind preflight resolves to
 * `display:none !important` — so the contraindication assertion, the exercise
 * names and the three media-state statements were satisfied by text no doctor
 * could see, and would have gone on passing if the section had stayed shut.
 *
 * WHAT `visibleText` ACTUALLY DOES, because the sentence that stood here said
 * it "drops what is not rendered" and that is a larger claim than the code
 * makes good. It drops `display:none`, and only from the root it is handed
 * downward: an ancestor ABOVE that root is never inspected. So the per-element
 * captures below (`row.video`, `row.name`, `criticalText`) still read their
 * text back with the whole section shut — measured with `#phases-body` at
 * `display:none`, the media cells returned "No demonstration needed" /
 * "Watch demonstration" / "No demonstration availableAdd video" exactly as
 * before, so the three media-state assertions were satisfied by text no doctor
 * could see and failed only because an earlier assertion failed first. That is
 * not coverage.
 *
 * `painted()` is the check those claims are pinned with. It walks from the
 * element up to the root, refusing `display:none`, `visibility:hidden` and
 * `opacity:0` anywhere on the chain, and intersecting the element's rect with
 * every ancestor that clips (`overflow` hidden or clip) on the axis it clips.
 * That catches the ordinary collapse this document is one refactor away from
 * — `max-height:0; overflow:hidden` — which leaves `textContent`,
 * `visibleText` AND Playwright's `toBeVisible()` all satisfied while the
 * content is clipped out of view. The contraindication keeps `toBeVisible()`
 * beside it, because a second independent statement of the same property is
 * worth its runtime on the one sentence that tells a doctor not to perform a
 * movement.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { mockRehabApi } from './fixtures/rehab-generation';
import { demonstrationWebm } from './fixtures/media/demonstration';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';
import { PLAN_DECISION_CLOSED_COPY } from '../src/components/plan-decision-closed-copy';

const LOCALES: Record<string, Record<string, string>> = {
  en: en as Record<string, string>,
  uz: uz as Record<string, string>,
  ru: ru as Record<string, string>,
  'uz-Cyrl': uzCyrl as Record<string, string>,
};

const PHONE = process.env.E2E_DOCTOR_PHONE ?? '+998901234567';
const PASSWORD = process.env.E2E_DOCTOR_PASSWORD ?? 'LocalDoctor12345';
// Component/visual replay is hermetic unless stack credentials are explicit.
// Default local credentials must not be submitted to the production API.
const LIVE_AUTH = Boolean(process.env.E2E_DOCTOR_PHONE && process.env.E2E_DOCTOR_PASSWORD);
test.beforeEach(async ({ page }) => {
  if (!LIVE_AUTH) await mockRehabApi(page);
});
const JOB_ID = 'aaaaaaaabbbbccccddddeeeeffff2222';

/* Distinctive enough that finding them cannot be a coincidental match against
   other plan prose. */
const CONTRAINDICATION = 'Do not perform during an active effusion';
const EXERCISES = [
  'Seated knee extension',
  'Pendulum swing',
  'Scapular setting in supine',
  'Wall slide',
];

/* One exercise in each of the three media states entities.py declares, plus a
   second `available` one, and exactly ONE contraindication across the four —
   because a rule that highlights everything highlights nothing, and the point
   of the highlight is that the other three rows do not carry it. */
const exercise = (over: Record<string, unknown>) => ({
  name: EXERCISES[0],
  sets: 3,
  reps: 12,
  frequency: 'Most days',
  days_per_week: 5,
  intensity: 'RPE 11-13',
  laterality: 'right',
  assistance_level: 'independent',
  weight_bearing: 'WBAT',
  hold_seconds: 3,
  rest_seconds: 60,
  monitoring: 'Watch for swelling that does not settle within an hour',
  progression: 'Add one set once twelve repetitions are comfortable',
  regression: 'Drop to two sets and remove the hold if swelling returns',
  precautions: 'Stop if the joint gives way or the wound feels hot',
  contraindications: '',
  origin: 'registry',
  evidence_source: 'Registry',
  evidence_level: 'B',
  has_video: false,
  /* `Exercise.video_url` is typed `str = ""` (backend entities.py:364), so an
     empty string is the emptiest thing the API can send for a movement with no
     demonstration. A fixture sending `null` would exercise the screen against
     state the product cannot produce. */
  video_url: '',
  media_state: 'not_required',
  ...over,
});

const RESULT = {
  plan_metadata: {
    patient_name: 'Structure fixture',
    diagnosis_short: 'Rotator cuff repair, six weeks post-operative',
    start_date: '2026-09-08',
    total_duration_weeks: 6,
    total_duration_days: 42,
  },
  verdict: 'proceed',
  decision: 'proceed',
  is_actionable: true,
  requires_doctor_review: true,
  abstention_reason: '',
  phases: [
    {
      phase_number: 1,
      phase_name: 'Protected range',
      duration: 'Weeks 1-2',
      goal: 'Restore pain-free passive range without loading the repair',
      entry_criteria: 'Wound healed, no effusion, sling tolerated',
      progression_criteria: 'Passive elevation to 120 degrees for three sessions',
      regression_criteria: 'Night pain returns, or resting pain rises above 5/10',
      exercises: [
        // not_required, and the only contraindication in the plan.
        exercise({ contraindications: CONTRAINDICATION + '.' }),
        exercise({
          name: EXERCISES[1],
          media_state: 'available',
          has_video: true,
          video_url: 'https://example.invalid/pendulum',
        }),
        // The one state a doctor can act on.
        exercise({ name: EXERCISES[2], media_state: 'unavailable', origin: 'ai_suggested' }),
      ],
    },
    {
      phase_number: 2,
      phase_name: 'Active assisted loading',
      duration: 'Weeks 3-6',
      goal: 'Regain active elevation and begin light strengthening',
      entry_criteria: 'Passive elevation 140 degrees, no night pain for one week',
      progression_criteria: 'Active elevation to 140 degrees against gravity',
      regression_criteria: 'Loss of 20 degrees of active range',
      exercises: [
        exercise({
          name: EXERCISES[3],
          media_state: 'available',
          has_video: true,
          video_url: 'https://example.invalid/wall-slide',
        }),
      ],
    },
  ],
};

/* The shape GET /plans/jobs/{id} actually returns: `job_id`, and `verdict` /
   `is_actionable` at the TOP level as well as inside the plan body
   (myrehab-backend api/schemas.py:157-167, routes.py:874-883). A fixture that
   carries them only inside `result` renders a `proceed` plan as withheld and
   suppresses the whole approval half of the decision. */
const JOB = {
  job_id: JOB_ID,
  status: 'succeeded',
  progress_step: 'done',
  patient_id: 1,
  clinic_id: 1,
  // The revision every job record carries (C3); media is bound to it (C8).
  edit_count: 0,
  verdict: 'proceed',
  is_actionable: true,
  escalation_level: 'routine',
  escalation_reasons: [],
  liveness: 'terminal',
  result: RESULT,
  created_at: '2026-09-04T00:00:00Z',
  completed_at: '2026-09-04T00:02:00Z',
};

async function signIn(page: Page, language: string) {
  await page.addInitScript((lang) => {
    try {
      localStorage.setItem('myrehab_lang', lang as string);
      localStorage.setItem('uz.lang', lang as string);
    } catch {
      /* a private window; the assertions below still hold */
    }
  }, language);
  if (!LIVE_AUTH) return;
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('input[name="phone"]');
  await page.waitForTimeout(1500); // hydration: a click before it lands submits nothing
  /* TWO ATTEMPTS, because neither failure of the first one is about this
     screen. The credential check answers in ~230ms; what the wait is really
     spent on is the dev server compiling the dashboard route on demand, which
     under several Chrome workers on a loaded machine has been measured past
     sixty seconds. And a click that lands before hydration finishes submits
     nothing at all and leaves the page sitting on /login with no error to
     read. A spec that fails for either reason reports the machine, not the
     product. */
  for (let attempt = 0; ; attempt += 1) {
    await page.fill('input[name="phone"]', PHONE);
    await page.fill('input[type="password"]', PASSWORD);
    await page.click('button[type="submit"]');
    try {
      await page.waitForURL((url) => !url.pathname.endsWith('/login'), { timeout: 60_000 });
      return;
    } catch (error) {
      if (attempt >= 1) throw error;
      await page.waitForTimeout(2000);
    }
  }
}

/** Serve one job payload, sign in, open it, and wait for the plan to paint. */
async function openPlan(page: Page, language: string, job: Record<string, unknown>) {
  await page.route(new RegExp(`/plans/jobs/${JOB_ID}(\\?|$)`), (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ...job,
        output_language: language,
        result: { ...(job.result as Record<string, unknown>), output_language: language },
      }),
    }),
  );
  /* The fixture's demonstration addresses do not resolve. Left to Chrome, every
     <video> the test opens waits on a DNS failure before it settles, which is
     time this spec would spend proving nothing. */
  await page.route(/example\.invalid/, (route) => route.abort());
  await signIn(page, language);
  await page.goto(`/dashboard/composer?job_id=${JOB_ID}`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('[data-testid="plan-workspace"]', { timeout: 60_000 });
  await page.waitForTimeout(2500);
}

/** Everything the assertions need, read from the live document in one pass. */
async function readStructure(page: Page) {
  return page.evaluate(() => {
    /* TEXT A DOCTOR CAN SEE, not text the document holds. `textContent`
       includes `display:none` subtrees; `innerText` excludes them but returns
       text the way CSS paints it, and this stylesheet uppercases twenty-seven
       selectors, so a locale string would stop matching for a reason that has
       nothing to do with the defect under test. This keeps the source casing.

       The walk tests `display`, not `checkVisibility()`: an element with
       `display: contents` generates no box of its own, so `checkVisibility()`
       reports it invisible while everything it contains is painted. The layout
       between the app shell and the plan uses it, and reading the page through
       `checkVisibility()` returned the navigation bar and nothing else.

       ITS LIMIT, STATED: it drops `display:none` found AT OR BELOW the root it
       is given and knows nothing about that root's own ancestors. Read from
       `document.body` the limit does not bite; read from one cell — which is
       how `row.video` and `criticalText` below are captured — a shut section
       above it is invisible to the walk and the text comes back in full.
       `painted()` is what those assertions are pinned with; this decides only
       which characters count as the statement. */
    const visibleText = (root: Node): string => {
      let out = '';
      const walk = (node: Node) => {
        if (node.nodeType === 3) {
          out += node.nodeValue ?? '';
          return;
        }
        if (node.nodeType !== 1) return;
        const element = node as Element;
        if (getComputedStyle(element).display === 'none') return;
        element.childNodes.forEach(walk);
      };
      walk(root);
      return out;
    };
    const shown = (element: Element | null) => {
      if (!element) return false;
      const check = (element as Element & { checkVisibility?: () => boolean }).checkVisibility;
      return typeof check === 'function' ? check.call(element) : true;
    };

    /* ON THE SCREEN, not merely in the layout. `checkVisibility()` and
       Playwright's `toBeVisible()` both answer "does this generate a box with a
       non-empty rect", and a box can have a perfectly good rect while an
       ancestor clips every pixel of it away — which is what an accordion
       animated with `max-height:0; overflow:hidden` does, and what these
       accordions would do the day someone animates them instead of toggling
       `hidden`. Measured on this fixture with `#phases-body` given
       `max-height:0; overflow:hidden`: every text assertion passed,
       `toBeVisible()` among them, with the contraindication clipped out of
       view.

       So: refuse `display:none`, `visibility:hidden` and `opacity:0` anywhere
       on the ancestor chain, and intersect the element's rect with each
       ancestor that CLIPS. Only `hidden` and `clip` count — `auto` and
       `scroll` can be scrolled to, so treating them as clipping would fail
       every element below the fold of a scroll container.

       WHAT IT ANSWERS IS "is any of this painted", not "is all of it". A clip
       that leaves a sliver passes: measured while writing this, `max-height:0;
       overflow:hidden` on `#phases-body` still paints 27px, because `overflow`
       clips to the padding box and the padding survives `max-height`. Zeroing
       the padding as a real collapse does takes it to nothing and this returns
       false. A partial clip is a layout bug for the eye to catch; a total one
       is a clinical sentence that is not on the screen, and that is what this
       is for. */
    const painted = (element: Element | null) => {
      if (!element) return false;
      const rect = element.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return false;
      let left = rect.left;
      let right = rect.right;
      let top = rect.top;
      let bottom = rect.bottom;
      for (let node: Element | null = element; node; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          return false;
        }
        if (node === element) continue;
        const clipX = style.overflowX === 'hidden' || style.overflowX === 'clip';
        const clipY = style.overflowY === 'hidden' || style.overflowY === 'clip';
        if (!clipX && !clipY) continue;
        const box = node.getBoundingClientRect();
        if (clipX) {
          left = Math.max(left, box.left);
          right = Math.min(right, box.right);
        }
        if (clipY) {
          top = Math.max(top, box.top);
          bottom = Math.min(bottom, box.bottom);
        }
        if (right - left <= 0 || bottom - top <= 0) return false;
      }
      return true;
    };

    /** Whether a section body is collapsed (not displayed), or null when the section is not rendered. */
    const sectionHidden = (id: string) => {
      const body = document.getElementById(id + '-body');
      return body ? getComputedStyle(body).display === 'none' : null;
    };

    const doc = document.querySelector('[data-testid="plan-workspace"]');
    const count = (selector: string) => document.querySelectorAll(selector).length;
    const box = (element: Element | null) => {
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      return { top: Math.round(rect.top + scrollY), bottom: Math.round(rect.bottom + scrollY) };
    };

    const hero = document.querySelector('[data-plan-identity]');
    /* The next thing in the document after the hero, whatever it is. The band
       under test is the distance to it. */
    const afterHero = hero?.nextElementSibling ?? null;

    const stickyInDoc = doc
      ? [...doc.querySelectorAll('*')]
          .filter((element) => getComputedStyle(element).position === 'sticky')
          /* A pinned header cell stands for its table's header row. */
          /* Only what is laid out: a sticky rule on a strip that is display:none at this width pins nothing. */
          .filter((element) => (element as HTMLElement).getClientRects().length > 0)
          /* The standing surfaces of the rebuilt review (9134b069), each by
             its hook: the review rail, which holds the section index
             ([data-composer-rail] with [data-plan-nav-strip] inside it), the
             identity strip ([data-plan-strip]), the decision bar
             ([data-plan-decision-bar]) and a prescription table's header row. */
          .map((element) =>
            element.closest('[data-exercise-head]')
              ? 'plan-etbl-header'
              : element.hasAttribute('data-composer-rail') && element.querySelector('[data-plan-nav-strip]')
                ? 'section-nav'
                : element.hasAttribute('data-plan-strip')
                  ? 'identity-strip'
                  : element.hasAttribute('data-plan-decision-bar')
                    ? 'decision-bar'
                    : (element.className as string).split(' ')[0],
          )
      : [];

    /* The plan a doctor reads (its head and body), not the composer frame around it. */
    const reading = [document.querySelector('[data-plan-identity]'), document.querySelector('[data-plan-main]')].filter(Boolean) as Element[];
    const tinyText = doc
      ? reading.flatMap((root) => [...root.querySelectorAll('*')])
          .filter((element) => element.children.length === 0 && (element.textContent ?? '').trim())
          .map((element) => parseFloat(getComputedStyle(element).fontSize))
          .filter((size) => size < 12).length
      : -1;

    /* One row per exercise carries its prescription, its guidance and its safety. */
    const qa = (row: Element, selector: string): Element[] => [...row.querySelectorAll(selector)];
    const rows = [...document.querySelectorAll('[data-exercise-row]')].map((row) => ({
      name: visibleText(row.querySelector('[data-exercise-name]') ?? row).trim(),
      visible: shown(row),
      painted: painted(row),
      namePainted: painted(row.querySelector('[data-exercise-name]')),
      videoPainted: painted(row.querySelector('[data-exercise-video]')),
      /* BOTH chips, not one of them. `.plan-tally` is emitted at most once by
         the JSX whatever the data says, so counting only it asserted a property
         of the source rather than of the rendered row, and could not observe
         clutter returning through the neutral `.plan-ex-more` chip beside it. */
      /* The coloured counts on the guidance bar (contraindications, precautions). */
      chips: qa(row, '[data-guide-count]').map((chip) =>
        visibleText(chip).trim(),
      ),
      critical: qa(row, '[data-exercise-critical]').length,
      criticalShown: qa(row, '[data-exercise-critical]').filter(shown).length,
      criticalPainted: qa(row, '[data-exercise-critical]').filter(painted).length,
      criticalText: qa(row, '[data-exercise-critical]')
        .map((element) => visibleText(element).trim())
        .join(' '),
      video: visibleText(row.querySelector('[data-exercise-video]') ?? document.createElement('i')).trim(),
    }));

    /* A <video> with nothing to play is the "empty broken frame" the media
       contract forbids; every rendered one must carry a real source. BOTH
       numbers, because the count of empty ones was asserted alone and there
       are none on the default screen — `available` rows render a button until
       it is clicked, so `document.querySelectorAll('[data-media-frame]').length === 0` in
       all three probe states and `toBe(0)` was an assertion over an empty set.
       The denominator travels with it now, and the pair is asserted where a
       player actually exists. */
    const videoFrames = {
      total: document.querySelectorAll('[data-media-frame]').length,
      empty: [...document.querySelectorAll('[data-media-frame]')].filter(
        (element) => !(element as HTMLVideoElement).getAttribute('src'),
      ).length,
    };

    const panel = document.querySelector('#plan-decision');
    /* The decision's submits: the buttons that submit the panel's forms,
       wherever they stand. Since 9134b069 the one Reject and the one Approve
       control are in the decision bar and submit the panel's forms by
       `form="plan-reject-form"` / `form="plan-approve-form"`. */
    const submits = panel
      ? [...document.querySelectorAll<HTMLButtonElement>('button[type="submit"]')]
          .filter((button) => button.form && panel.contains(button.form))
          .filter(shown)
          .map((button) => ({
            label: visibleText(button).trim(),
            ...(box(button) as { top: number; bottom: number }),
          }))
      : [];

    return {
      viewportWidth: window.innerWidth,
      /* The two halves live in one block with nothing between them. Below the
         width that fits two columns the block stacks, which is the design; the
         geometric check above is scoped to the widths where it does not. */
      decisionHalves: count('[data-decision-forms] > *'),
      /* WHICH half is which, so a blocked branch can be told from a live form
         without reading a label out of a table this spec cannot import. */
      decisionFormKinds: [...document.querySelectorAll('[data-decision-forms] > *')].map((element) => element.getAttribute('data-decision-half') ?? 'other'),
      decisionBlocked: [...document.querySelectorAll('[data-decision-half="blocked"]')]
        .filter(shown)
        .map((element) => visibleText(element).trim()),
      /* The SENTENCE each shut half prints, not just how many there are.
         `decisionBlocked.length === 2` counts elements while its message says
         "neither half is readable", which two empty divs would satisfy. */
      decisionBlockedBodies: [
        ...document.querySelectorAll('[data-decision-half="blocked"] [data-decision-reason]'),
      ].map((element) => visibleText(element).trim()),
      decisionPanels: count('#plan-decision'),
      decisionNote: visibleText(
        document.querySelector('[data-decision-note]') ?? document.createElement('i'),
      ).trim(),
      /* The section index is one strip at any width: the rail list from xl, the chip bar below it. */
      chapterStrips: [...document.querySelectorAll('[data-plan-nav-strip]')].filter(shown).length,
      legacyIndex: count('.plan-index'),
      legacyDecisionBar: count('.plan-decision-bar'),
      chapterButtons: [...document.querySelectorAll('[data-plan-nav-strip] [data-plan-nav]')].filter(shown).map((b) =>
        (b.textContent ?? '').trim(),
      ),
      stickyInDoc,
      heroGap: hero && afterHero ? box(afterHero)!.top - box(hero)!.bottom : -1,
      tinyText,
      rows,
      videoFrames,
      criticalTotal: count('.plan-ex-critical'),
      sectionsHidden: {
        overview: sectionHidden('overview'),
        phases: sectionHidden('phases'),
        safety: sectionHidden('safety'),
      },
      decisionSubmits: submits,
      /* The Deliver control, which is what makes "Delivery is the remaining
         step" either a true statement or a false one. */
      deliverControls: [...document.querySelectorAll('[data-deliver]')]
        .filter(shown)
        .map((button) => visibleText(button).trim()),
      addVideoButtons: [...document.querySelectorAll('[data-exercise-media]:not([data-media-editing]) [data-media-add]')]
        .filter(shown)
        .map((b) => visibleText(b).trim()),
      body: visibleText(document.body),
    };
  });
}

for (const [language, copy] of Object.entries(LOCALES)) {
  test(`the generated plan reads as one document with one decision in ${language}`, async ({
    page,
  }) => {
    test.setTimeout(240_000);

    await openPlan(page, language, JOB);

    const found = await readStructure(page);

    // ---- one navigation surface, not three -------------------------------
    expect(found.chapterStrips, 'the plan must carry exactly one chapter strip').toBe(1);
    expect(found.legacyIndex, 'the duplicate section index is back').toBe(0);
    expect(
      new Set(found.chapterButtons).size,
      'the chapter strip lists a section twice',
    ).toBe(found.chapterButtons.length);

    // ---- one standing surface inside the document ------------------------
    /* The standing surfaces, by design, and nothing else: the section index
       (the review rail from xl), the identity strip, the decision bar and a
       prescription table's header row while its rows scroll (9134b069). */
    expect(
      found.stickyInDoc.filter((name) => !['section-nav', 'identity-strip', 'decision-bar', 'plan-etbl-header'].includes(name)),
      'the plan document pins a surface that is neither the outline, the identity strip nor the decision bar',
    ).toEqual([]);
    expect(found.legacyDecisionBar, 'the second sticky footer is back').toBe(0);

    // ---- no band of white where navigation used to reserve space ---------
    expect(
      found.heroGap,
      `the hero is followed by ${found.heroGap}px of nothing`,
    ).toBeLessThanOrEqual(32);

    // ---- nothing a doctor reads is smaller than 12px ----------------------
    expect(found.tinyText, 'text below the 12px floor is back on the plan').toBe(0);

    // ---- an exercise is never hidden, and never shows a dead frame -------
    expect(found.rows.length, 'an exercise is missing from the table').toBe(EXERCISES.length);
    for (const row of found.rows) {
      expect(row.visible, `${row.name} is in the document but not on the screen`).toBe(true);
      /* `visible` is `checkVisibility()`, which a clipped row still passes. */
      expect(row.painted, `${row.name} generates a box that nothing paints`).toBe(true);
      expect(row.namePainted, `${row.name} is a name no doctor can read`).toBe(true);
    }
    for (const name of EXERCISES) {
      expect(found.body, `${name} is not on the screen`).toContain(name);
    }

    // ---- the contraindication is read, not counted -----------------------
    /* The claim is that a doctor meeting the DEFAULT screen can read the
       sentence that says not to perform a movement. Playwright's own visibility
       check states it in the terms the claim is made in; the section holding it
       opens without a click because the plan carries a contraindication. */
    await expect(
      page.locator('[data-exercise-critical]'),
      'the contraindication is not visible on the default screen',
    ).toBeVisible();
    const critical = found.rows.filter((row) => row.critical > 0);
    expect(critical.length, 'exactly one exercise carries a contraindication').toBe(1);
    expect(critical[0].name, 'the wrong exercise is flagged').toContain(EXERCISES[0]);
    expect(
      critical[0].criticalShown,
      'the contraindication block is in the document and off the screen',
    ).toBe(1);
    expect(
      critical[0].criticalPainted,
      'the contraindication block has a box but every pixel of it is clipped away',
    ).toBe(1);
    expect(
      critical[0].criticalText,
      'the contraindication is not printed in full on the row that carries it',
    ).toContain(CONTRAINDICATION);
    expect(
      found.body,
      'the contraindication is not on screen without opening anything',
    ).toContain(CONTRAINDICATION);
    expect(copy.planChipContra, `${language} is missing planChipContra`).toBeTruthy();
    expect(found.body, `${language}: the contraindication label is not shown`).toContain(
      copy.planChipContra,
    );
    for (const row of found.rows) {
      /* Two is the ceiling, and two is the measured result: one safety-bearing
         count and one neutral count, where there used to be four pills on every
         row. The change is 4 -> 2, not 4 -> 1. */
      expect(
        row.chips.length,
        `${row.name} stacks ${row.chips.length} chips (${row.chips.join(' | ')}); two is the ceiling`,
      ).toBeLessThanOrEqual(2);
      for (const chip of row.chips) {
        expect(
          chip,
          `${row.name} folds the contraindication back into a chip: "${chip}"`,
        ).not.toContain(copy.planChipContra);
      }
    }

    // ---- the three media states are three different statements -----------
    expect(copy.planMediaStateNotRequired, `${language} is missing planMediaStateNotRequired`).toBeTruthy();
    /* The missing demonstration is named as the rebuilt review names it (9134b069:
       three explicit media lines; planMediaStateMissing was replaced by planNoInternalVideo). */
    expect(copy.planNoInternalVideo, `${language} is missing planNoInternalVideo`).toBeTruthy();
    expect(copy.planExAddVideo, `${language} is missing planExAddVideo`).toBeTruthy();
    expect(copy.planWatchVideo, `${language} is missing planWatchVideo`).toBeTruthy();
    const byName = (name: string) => found.rows.find((row) => row.name.startsWith(name))!;
    /* THE CELL FIRST, THEN WHAT IT SAYS. Each of the three statements below is
       read out of one `.td-vid`, and `visibleText` cannot see a section shut
       above that cell — so without this the three media-state assertions pass
       on text no doctor can reach. */
    for (const name of [EXERCISES[0], EXERCISES[1], EXERCISES[2]]) {
      expect(
        byName(name).videoPainted,
        `${name}: the media cell states its media state where nobody can read it`,
      ).toBe(true);
    }
    expect(
      byName(EXERCISES[0]).video,
      'a movement that needs no demonstration must say so',
    ).toContain(copy.planMediaStateNotRequired);
    expect(
      byName(EXERCISES[0]).video,
      'a complete exercise must not be asked for a video',
    ).not.toContain(copy.planExAddVideo);
    expect(byName(EXERCISES[1]).video, 'the internal demonstration is not offered').toContain(
      copy.planWatchVideo,
    );
    expect(byName(EXERCISES[2]).video, 'the missing demonstration is not named').toContain(
      copy.planNoInternalVideo,
    );
    expect(
      found.addVideoButtons,
      'the one media state a doctor can act on offers no way to act',
    ).toContain(copy.planExAddVideo);

    // ---- the decision is complete, and its two halves are adjacent -------
    expect(copy.planDecisionPanelNote, `${language} is missing planDecisionPanelNote`).toBeTruthy();
    expect(found.body, `${language}: the decision panel does not say what it does`).toContain(
      copy.planDecisionPanelNote,
    );
    expect(
      found.decisionSubmits.length,
      'the decision must offer both approval and rejection',
    ).toBe(2);
    expect(
      found.decisionHalves,
      'the two halves of the decision must be the only things in one block',
    ).toBe(2);
    expect(
      found.decisionFormKinds,
      'an actionable plan must offer two live decision forms',
    ).toEqual(['approve', 'reject']);
    /* Adjacent, in whichever layout holds the decision: side by side in a
       full-width panel; stacked, reject directly beneath approve, in the
       review column where the decision sits beside the plan. */
    const stacking = await page.evaluate(() => {
      const forms = [...document.querySelectorAll<HTMLElement>('#plan-decision [data-decision-forms] > *')].map((el) => el.getBoundingClientRect());
      /* Stacked when the panel is too narrow for two columns: reject then sits directly under approve. */
      return { inRail: forms.length === 2 && forms[1].top >= forms[0].bottom - 1, gap: forms.length === 2 ? forms[1].top - forms[0].bottom : -1 };
    });
    if (stacking.inRail) {
      expect(stacking.gap, 'reject does not directly follow approve in the review column').toBeGreaterThanOrEqual(0);
      expect(stacking.gap, 'reject does not directly follow approve in the review column').toBeLessThanOrEqual(32);
    } else if (found.viewportWidth >= 900) {
      const [first, second] = found.decisionSubmits;
      expect(
        Math.abs(first.top - second.top),
        'approve and reject are not side by side',
      ).toBeLessThanOrEqual(160);
    }
  });
}

/* THE HALF THAT IS NOT OFFERED STILL HAS TO SAY WHY.
   The test above drives a `proceed`, unapproved job, where both halves are live
   forms — a fixture that by construction can never enter either `is-blocked`
   branch. The branch that matters clinically is the other one:
   approval_use_case.py refuses a fail-closed result outright, so a
   contraindicated plan has no Approve, and an absence with no sentence beside
   it is the defect this panel was rebuilt to remove. */
for (const [language, copy] of Object.entries(LOCALES)) {
  test(`a plan that cannot be approved says why, beside a live rejection, in ${language}`, async ({
    page,
  }) => {
    test.setTimeout(240_000);

    await openPlan(page, language, {
      ...JOB,
      verdict: 'contraindicated',
      is_actionable: false,
      result: { ...RESULT, verdict: 'contraindicated', is_actionable: false },
    });

    const found = await readStructure(page);

    expect(found.decisionPanels, 'the decision panel is gone entirely').toBe(1);
    expect(
      found.decisionFormKinds,
      'a withheld approval must still occupy its half, beside a live rejection',
    ).toEqual(['blocked', 'reject']);
    expect(
      found.decisionBlocked.length,
      'the unavailable half renders nothing a doctor can read',
    ).toBe(1);
    expect(copy.planApproveUnavailable, `${language} is missing planApproveUnavailable`).toBeTruthy();
    expect(
      found.decisionBlocked[0],
      `${language}: the blocked half does not state why approval is unavailable`,
    ).toContain(copy.planApproveUnavailable);
    /* The route forward is the half that IS open, and it is still open. */
    expect(
      found.decisionSubmits.length,
      'a contraindicated plan must still be closable by rejection',
    ).toBe(1);
    /* The panel's note describes a decision that is open, and one is. */
    expect(found.decisionNote, `${language}: the panel stopped saying what a decision does`).toBe(
      copy.planDecisionPanelNote,
    );
  });
}

/* AND WHEN NEITHER HALF IS OPEN, THE PANEL STILL STANDS — SAYING WHICH STATE.
   `hasReviewableResult` is false for every terminal status except 'succeeded',
   so an approved, rejected, approving or held job dropped the panel, both
   halves and the note together: a doctor read the whole plan and found nothing
   at the foot of it and no statement of why.

   ONE FIXTURE AND A LENGTH CHECK IS NOT A TEST OF THAT. What stood here drove
   `approved` alone and asserted the note was longer than twenty characters and
   was not the open-decision note. Measured, the five closed sentences run 57 to
   112 characters and all five differ from the open note, so every one of them
   satisfied both assertions for every status — an approved plan telling the
   doctor "This plan was rejected and closed with a clinical reason" shipped
   green. Each case below names the exact sentence its status must produce, in
   the language under test, out of the same table the component renders from.

   THE APPROVED CASE IS TWO CASES, because the sentence depends on something
   other than the status. Deliver renders from `approval`, recovered by a second
   call — GET /plans/jobs?status=approved, the only endpoint carrying plan_id —
   which the gate deliberately lets fail rather than block the review on it. Sent
   500, the panel used to say "Delivery is the remaining step" beside no Deliver
   button and no statement that anything had failed. */
type ClosedCase = {
  id: string;
  job: Record<string, unknown>;
  /** null when the gate makes no lookup for this status. */
  lookup: { status: number; body: string } | null;
  deliverable: boolean;
  /* Structural, not `typeof ...['en']`: the table is `as const`, so every
     language has its own literal types and an `en`-shaped parameter rejects
     the other three. */
  note: (copy: Record<keyof (typeof PLAN_DECISION_CLOSED_COPY)['en'], string>) => string;
};

const CLOSED_CASES: ClosedCase[] = [
  {
    id: 'approved, with its delivery record readable',
    job: { status: 'approved' },
    lookup: {
      status: 200,
      body: JSON.stringify({ items: [{ job_id: JOB_ID, plan_id: 9001, patient_id: 1 }] }),
    },
    deliverable: true,
    note: (copy) => copy.approvedDeliverable,
  },
  {
    id: 'approved, with its delivery record unreadable',
    job: { status: 'approved' },
    lookup: { status: 500, body: '{}' },
    deliverable: false,
    note: (copy) => copy.approvedNoControl,
  },
  {
    id: 'being approved',
    job: { status: 'approving' },
    lookup: null,
    deliverable: false,
    note: (copy) => copy.approving,
  },
  {
    id: 'rejected',
    job: { status: 'rejected' },
    lookup: null,
    deliverable: false,
    note: (copy) => copy.rejected,
  },
];

for (const language of Object.keys(LOCALES)) {
  for (const closedCase of CLOSED_CASES) {
    test(`a job ${closedCase.id} states that exact reason, in ${language}`, async ({ page }) => {
      test.setTimeout(240_000);

      if (closedCase.lookup) {
        await page.route(/\/plans\/jobs\?status=approved/, (route) =>
          route.fulfill({
            status: closedCase.lookup!.status,
            contentType: 'application/json',
            body: closedCase.lookup!.body,
          }),
        );
      }
      await openPlan(page, language, { ...JOB, ...closedCase.job });

      const found = await readStructure(page);
      const closedCopy = PLAN_DECISION_CLOSED_COPY[language as keyof typeof PLAN_DECISION_CLOSED_COPY];

      expect(found.decisionPanels, 'the decision panel vanished with the decision').toBe(1);
      expect(found.decisionFormKinds, 'both halves must still be named').toEqual([
        'blocked',
        'blocked',
      ]);
      expect(found.decisionBlocked.length, 'a shut half is missing from the panel').toBe(2);
      /* WHAT the halves say, not how many of them there are. */
      expect(
        found.decisionBlockedBodies,
        `${language}: a shut half of the decision reads back nothing`,
      ).toEqual([closedCopy.half, closedCopy.half]);
      expect(
        found.decisionSubmits.length,
        'a closed job must offer neither approval nor rejection',
      ).toBe(0);

      /* THE REASON ITSELF. Not "something long enough" — the sentence this
         status, in this language, is supposed to produce. */
      expect(
        found.decisionNote,
        `${language}: the panel states the wrong reason for a job ${closedCase.id}`,
      ).toBe(closedCase.note(closedCopy));
      expect(
        found.decisionNote,
        `${language}: the note for an open decision is shown over a closed one`,
      ).not.toBe(LOCALES[language].planDecisionPanelNote);

      /* AND THE STEP IT NAMES IS ONE THE SCREEN OFFERS. */
      expect(
        found.deliverControls.length,
        `${language}: deliver controls ${JSON.stringify(found.deliverControls)} for a job ${closedCase.id}`,
      ).toBe(closedCase.deliverable ? 1 : 0);
      if (!closedCase.deliverable) {
        expect(
          found.decisionNote,
          `${language}: the panel promises delivery with no Deliver control on screen`,
        ).not.toBe(closedCopy.approvedDeliverable);
      }
    });
  }
}

/* AND ONE STATUS THAT NEVER REACHES THE PANEL, SO IT HAS NO SENTENCE THERE.
   `needs_clinician_input` is a run that produced NO plan. The doctor sees
   three screens — case input, progression, generated plan — and a hold is
   stated INSIDE the progression, which then leads back to the case
   (docs/mandates/2026-09-05-three-screen-doctor-ux-mandate.md). The
   reconciliation page that used to own this status was a fourth screen and
   is gone. Asserted here so that routing the status into the plan screen
   again — where the panel has no sentence for it — is caught. */
test('a job waiting on clinician input is stated by the progression, not a closed decision', async ({
  page,
}) => {
  test.setTimeout(240_000);

  await page.route(new RegExp(`/plans/jobs/${JOB_ID}(\\?|$)`), (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ ...JOB, status: 'needs_clinician_input', output_language: 'en' }),
    }),
  );
  await signIn(page, 'en');
  await page.goto(`/dashboard/composer?job_id=${JOB_ID}`, { waitUntil: 'domcontentloaded' });
  await expect(
    page.locator('[data-screen="progress"]'),
    'a held generation is not stated by the progression',
  ).toHaveAttribute('data-progression-state', 'clinical_review_required', { timeout: 60_000 });
  await expect(page.getByRole('button', { name: en['prog.action.backToCase'] })).toBeVisible();

  expect(
    await page.locator('[data-testid="plan-workspace"]').count(),
    'a paused generation rendered a plan document to review',
  ).toBe(0);
  expect(
    await page.locator('#plan-decision').count(),
    'a paused generation reached the decision panel, which has no sentence for it',
  ).toBe(0);
});

/* PROGRESSIVE DISCLOSURE IS THE OTHER HALF OF THE CONTRAINDICATION RULE.
   The phase table opens without a click when the plan carries a
   contraindication — asserted above — and what makes that mean anything is
   that it stays shut when the plan does not. The suite had exactly one plan
   fixture and it always carried a contraindication, so `phases:
   hasContraindication` was indistinguishable from `phases: true`: the whole
   document could be opened on everything with every test still green, and the
   progressive disclosure the change's own comment says it preserves would be
   gone with nothing to say so. */
test('a plan with nothing to refuse still opens the phase table: the prescription is the plan', async ({ page }) => {
  test.setTimeout(240_000);

  const noContraindication = {
    ...RESULT,
    phases: RESULT.phases.map((phase) => ({
      ...phase,
      exercises: phase.exercises.map((item) => ({ ...item, contraindications: '' })),
    })),
  };
  await openPlan(page, 'en', { ...JOB, result: noContraindication });

  const found = await readStructure(page);

  expect(found.criticalTotal, 'the fixture still carries a contraindication').toBe(0);
  /* The rows are still RENDERED — that is the point: shut, not absent. */
  expect(found.rows.length, 'the phase table stopped rendering its rows').toBe(EXERCISES.length);
  /* Board review round 2: prescriptions open by default whatever the plan
     says about contraindications — a doctor never guesses which closed header
     hides the dose. */
  expect(found.sectionsHidden.phases, 'the phase table must open by default').toBe(false);
  expect(
    found.rows.filter((row) => row.painted).length,
    'an open phase table must paint its exercise rows',
  ).toBe(EXERCISES.length);
  /* And the sections that open for a reason other than a contraindication are
     unaffected, so this is disclosure and not a dead accordion. */
  expect(found.sectionsHidden.overview, 'the overview must open without a click').toBe(false);
  expect(found.sectionsHidden.safety, 'the safety section must open without a click').toBe(
    false,
  );
});

/* NOTHING IS ATTACHED TO A CLINICAL PLAN UNWATCHED.
   The media contract's leading safety property, and the only interactive flow
   on this screen. `use_case.py` fills `video_url` only when it is blank, so a
   doctor-attached address is authoritative for every patient handed this plan:
   a link that 404s, points at the wrong movement, or plays nothing is a wrong
   demonstration with a clinician's name on it.

   WHAT THE GATE USED TO BE, AND WHY THIS TEST WAS NO PROOF OF IT. Confirm was
   enabled by the Preview CLICK — `onClick={() => setVideoPreview(videoDraft)}`
   — which fires whether or not anything resolves, and the test that stood here
   previewed `https://example.invalid/...` under `openPlan`'s own abort route.
   So it passed in a run where every demonstration request was aborted and no
   frame ever decoded: it asserted that a <video> element carried the src the
   click had just written. A doctor could confirm an address that resolved to
   nothing, and a green regression test stood behind the opposite claim.

   C8 MOVED THE GATE TO THE SERVER'S COPY. The server imports the address
   (POST …/media/preview), the doctor watches that copy from a blob: URL, and
   Confirm (POST …/confirm) opens only once the preview has decoded a picture
   (exercise-video.tsx). A raw address never travels through /edit, which
   validate_video_edits refuses. Three addresses below — one whose copy no
   browser can decode and two that decode — and the difference between them is
   the whole test. */

/* A real, decodable WebM made by Chrome itself: the gate needs a picture
   (videoWidth > 0), which no inline audio clip has. */

test('a demonstration cannot be attached until the browser has played it', async ({ page }) => {
  test.setTimeout(240_000);

  const DEAD = 'https://example.invalid/no-such-demonstration';
  const FIRST = 'https://example.invalid/scapular-setting';
  const SECOND = 'https://example.invalid/scapular-setting-alternative';

  const edits: Array<Record<string, unknown>> = [];
  const confirms: Array<Record<string, unknown>> = [];
  await page.route(new RegExp(`/plans/jobs/${JOB_ID}/edit`), async (route) => {
    edits.push(route.request().postDataJSON() as Record<string, unknown>);
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
  });

  await openPlan(page, 'en', JOB);

  /* The server's side of C8: each address imports as its own asset, served
     back with the session. DEAD's copy is bytes no browser can decode. */
  const video = demonstrationWebm();
  const ASSETS: Record<string, string> = { [DEAD]: 'assetdead', [FIRST]: 'assetfirst', [SECOND]: 'assetsecond' };
  await page.route(new RegExp(`/plans/jobs/${JOB_ID}/media/`), async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (status: number, body: unknown) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path.endsWith('/media/preview')) {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      const asset = ASSETS[String(body.source_url)];
      return json(201, {
        asset_id: asset, preview_token: `preview-token-${asset}-00000000`, preview_path: `/plans/jobs/${JOB_ID}/media/${asset}/content`,
        exercise_path: body.exercise_path, patient_id: body.expected_patient_id, edit_count: body.expected_edit_count,
        content_type: 'video/webm', content_size: video.length, expires_at: '2026-09-12T11:00:00Z',
      });
    }
    if (path.endsWith('/confirm')) {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      const asset = path.split('/').at(-2);
      confirms.push({ asset, ...body });
      return json(200, {
        job_id: JOB_ID, patient_id: 1, edit_count: 1, asset_id: asset, exercise_path: body.exercise_path,
        video_url: `http://127.0.0.1:8123/api/plans/jobs/${JOB_ID}/media/${asset}/content`, status: 'confirmed', replayed: false,
      });
    }
    return route.fulfill({ status: 200, contentType: 'video/webm', body: path.includes(ASSETS[DEAD]) ? Buffer.from('not a video') : video });
  });

  const copy = LOCALES.en;
  const row = page.locator('[data-exercise-row]', { hasText: EXERCISES[2] });
  const enabled = async (control: Locator) => !(await control.isDisabled());
  const frames = () =>
    page.evaluate(() => ({
      total: document.querySelectorAll('[data-media-frame]').length,
      empty: [...document.querySelectorAll('[data-media-frame]')].filter(
        (element) => !(element as HTMLVideoElement).getAttribute('src'),
      ).length,
    }));

  await row.locator('[data-exercise-media]').getByRole('button', { name: en.planExAddVideo }).click();

  const url = row.locator('[data-media-url-input]');
  const preview = row.getByRole('button', { name: copy.planExPreviewVideo, exact: true });
  const confirm = row.getByRole('button', { name: copy.planExConfirmVideo, exact: true });
  const refused = row.getByText(copy.planExVideoUnplayable, { exact: true });
  await expect(url, 'the address field did not open').toBeVisible();

  // An empty field confirms nothing, and previews nothing.
  expect(await enabled(confirm), 'Confirm is live with no address at all').toBe(false);
  expect(await enabled(preview), 'Preview is live with no address at all').toBe(false);

  await url.fill(DEAD);
  expect(await enabled(confirm), 'Confirm is live on an address nobody has watched').toBe(false);
  expect(await enabled(preview), 'Preview is dead on a filled address').toBe(true);
  expect(edits, 'an edit was posted before anything was confirmed').toHaveLength(0);

  /* THE GATE, PUT THE QUESTION IT CLAIMS TO ANSWER. This address's copy
     decodes to nothing. The player opens on it, the browser refuses it, and
     Confirm has to stay shut — with a sentence beside it, because a grey button
     on its own is indistinguishable from a broken screen. */
  await preview.click();
  await expect(
    row.locator('[data-media-frame]'),
    'Preview opened no player on the server copy',
  ).toHaveAttribute('src', /^blob:/);
  await expect(refused, 'an address that plays nothing is refused silently').toBeVisible();
  expect(await enabled(confirm), 'Confirm opened on an address that never loaded').toBe(false);
  await page.waitForTimeout(1500);
  expect(await enabled(confirm), 'Confirm opened late on an address that never loaded').toBe(false);
  expect(edits, 'an edit was posted for an address that played nothing').toHaveLength(0);

  /* AND WHEN IT DOES LOAD, the gate opens — otherwise the assertion above is
     satisfied by a Confirm button that is simply always dead. */
  await url.fill(FIRST);
  await expect(refused, 'the refusal survived a change of address').toHaveCount(0);
  await expect(
    row.locator('[data-media-frame]'),
    'the player survived a change of address',
  ).toHaveCount(0);
  await preview.click();
  await expect
    .poll(() => confirm.isDisabled(), {
      message: 'Confirm stayed shut on a demonstration the browser decoded',
      timeout: 20_000,
    })
    .toBe(false);

  /* THE EMPTY FRAME, ASSERTED WHERE ONE COULD EXIST. On the default screen
     `document.querySelectorAll('[data-media-frame]').length` is 0 in all three media states
     — `available` rows render a button until it is clicked — so the same
     assertion in the structure test above was over an empty set and could not
     fail. Both players are opened here first: the preview above, and the
     internal demonstration on the `available` row, which is the other branch
     that can put a <video> on this screen. */
  const watch = page
    .locator('[data-exercise-row]', { hasText: EXERCISES[1] })
    .getByRole('button', { name: copy.planWatchVideo, exact: true });
  await watch.click();
  await expect(
    page.locator('[data-exercise-row]', { hasText: EXERCISES[1] }).locator('[data-media-frame]'),
    'the internal demonstration opened no player',
  ).toHaveCount(1);

  const open = await frames();
  expect(open.total, 'no player is open, so the frame check below proves nothing').toBe(2);
  expect(open.empty, 'a video element rendered with no source').toBe(0);

  /* THE INVALIDATION. Watching one address and then typing another must not
     leave Confirm holding the door open for the one nobody saw. */
  await url.fill(SECOND);
  await expect(
    row.locator('[data-media-frame]'),
    'the player survived a change of address',
  ).toHaveCount(0);
  expect(await enabled(confirm), 'Confirm survived a change of address').toBe(false);
  expect(edits, 'an edit was posted for an address nobody watched').toHaveLength(0);

  await preview.click();
  await expect
    .poll(() => confirm.isDisabled(), {
      message: 'Confirm stayed shut on the second demonstration',
      timeout: 20_000,
    })
    .toBe(false);
  await confirm.click();

  await expect
    .poll(() => confirms.length, { message: 'the confirmed demonstration was never sent' })
    .toBe(1);
  expect(
    confirms[0],
    'the plan was bound to a copy other than the one on screen',
  ).toEqual({
    asset: ASSETS[SECOND],
    preview_token: `preview-token-${ASSETS[SECOND]}-00000000`,
    exercise_path: 'phases.0.exercises.2',
    expected_patient_id: 1,
    expected_edit_count: 0,
  });
  expect(edits, 'a raw address was written through /edit').toHaveLength(0);
  await expect(row.getByRole('button', { name: copy.planWatchVideo, exact: true })).toBeVisible();
});

/* v2 refuses a preview or a confirmation by status (media_service
   MediaBindingError -> media_routes): 409 the plan changed, 410 expired, 429
   capacity, 404 gone. Every refused preview read "This address could not be
   imported", so a doctor whose plan revision had moved kept trying other
   addresses. Each status is now said for what it is. */
for (const [status, key] of [[409, 'planVideoPlanChanged'], [410, 'planVideoExpired'], [429, 'planVideoCapacity'], [404, 'planVideoGone']] as const) {
  test(`a preview refused ${status} says why, not that the address is bad`, async ({ page }) => {
    await openPlan(page, 'en', JOB);
    await page.route(new RegExp(`/plans/jobs/${JOB_ID}/media/preview`), (route) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify({ success: false, error: { code: 'CONFLICT', message: 'server words' } }) }),
    );
    const row = page.locator('[data-exercise-row]', { hasText: EXERCISES[2] });
    await row.locator('[data-exercise-media]').getByRole('button', { name: en.planExAddVideo }).click();
    await row.locator('[data-media-url-input]').fill('https://example.invalid/scapular-setting');
    await row.getByRole('button', { name: LOCALES.en.planExPreviewVideo, exact: true }).click();
    await expect(row.getByText(LOCALES.en[key], { exact: true })).toBeVisible();
    await expect(row.getByText(LOCALES.en.planVideoImportFailed, { exact: true })).toHaveCount(0);
  });
}
