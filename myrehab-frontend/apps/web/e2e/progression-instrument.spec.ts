/**
 * The generation instrument is a projection of the record, never a clock.
 *
 * The job endpoint is stubbed by path; each test serves one durable state and
 * asserts what the instrument, the legend and the headline say about it. A
 * state the server did not report is never shown as reached.
 */
import { expect, test, type Page } from "@playwright/test";
import { API_GLOB, apiPath } from "./support/local-api";
import { asServed } from "./support/server-phases";
import { countOf, expectProgression, locale, localeBundle, progression, rowStates, words } from "./support/progression";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const JOB_ID = "progressioninstrument01";

function job(status: string, step: string, extra: Record<string, unknown> = {}) {
  return {
    job_id: JOB_ID,
    status,
    progress_step: step,
    patient_id: 42,
    output_language: "en",
    created_at: new Date(Date.now() - 90_000).toISOString(),
    started_at: new Date(Date.now() - 80_000).toISOString(),
    completed_at: null,
    heartbeat_at: new Date().toISOString(),
    attempt_count: 1,
    escalation_level: null,
    escalation_reasons: [],
    verdict: null,
    is_actionable: false,
    liveness: "live",
    edit_count: 0,
    has_original_result: false,
    result: null,
    error_code: null,
    error_message: null,
    ...extra,
  };
}

async function serve(page: Page, payload: Record<string, unknown>) {
  await page.route(API_GLOB, async (route) => {
    const endpoint = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (endpoint === "/auth/session-context")
      return json({ role: "doctor", user_id: 1, display_name: "Dr Local", current_clinic_slug: "qa", workspace_read_only: false });
    if (endpoint === `/plans/jobs/${JOB_ID}`) return json(asServed(payload));
    if (endpoint === "/plans/jobs") return json({ items: [] });
    if (endpoint === "/doctor-patient/my") return json([{ patient_id: 42, name: "Dilshod Karimov", diagnosis: null }]);
    return json({}, 404);
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${JOB_ID}`, { waitUntil: "domcontentloaded" });
  await page.locator('[data-screen="progress"]').waitFor({ state: "visible", timeout: 30_000 });
}

const states = async (page: Page) => rowStates(await progression(page));

/* The line at the dial's centre names where the run is (the Align rebuild
   moved it there from the heading, which now names the run itself). */
test("phase 1 running: one element active, two pending, the centre names understanding", async ({ page }) => {
  await serve(page, job("running", "assess_patient_context"));
  await expect.poll(() => states(page)).toBe("current,todo,todo");
  const condition = await progression(page);
  expect(condition.centre).toEqual(locale("prog.phase.understanding"));
  await expect(page.locator("[data-progression-centre]")).toHaveText(localeBundle("en")["prog.phase.understanding"]);
  // Nothing completed, and it is live.
  expect(countOf(condition)).toBe("0/3");
  expect(condition.state).toBe("live");
});

test("phase 2 running: the first element is done and the second active", async ({ page }) => {
  await serve(page, job("running", "author_grounded_rehabilitation_plan"));
  await expect.poll(() => states(page)).toBe("done,current,todo");
  expect((await progression(page)).centre).toEqual(locale("prog.phase.constructing"));
  await expect(page.locator("[data-progression-centre]")).toHaveText(localeBundle("en")["prog.phase.constructing"]);
});

test("phase 3 repairing: the running phase says the findings are being corrected", async ({ page }) => {
  await serve(page, job("running", "repair_rejected_artifact_paths"));
  await expect.poll(() => states(page)).toBe("done,done,current");
  const condition = await progression(page);
  /* The centre names the correction step itself while it runs (4d3164b3,
     currentCorrectionStep in plan-generation-progress.tsx), not the phase. */
  expect(condition.centre).toEqual({ table: "stage", key: "repair_rejected_artifact_paths" });
  expect(condition.work).toEqual([locale("prog.work.repair")]);
  await expect(page.locator("[data-layer-work]")).toHaveText(words(locale("prog.work.repair")));
});

test("a held run shows the server's phases for the hold; nothing later is shown as reached", async ({ page }) => {
  await serve(
    page,
    job("needs_clinician_input", "verify_complete_artifact", {
      completed_at: new Date().toISOString(),
      liveness: "terminal",
      verdict: "insufficient_information",
      escalation_level: "escalated",
      escalation_reasons: [{ code: "claim_unverified", count: null, total: null, verdict: null }],
    }),
  );
  /* The server's phases for a hold (phases_for, C3): the phases it finished
     are done; the one it stopped in is done only when every call it made
     there completed, and pending otherwise. This record has no completed
     call in verifying, so it is pending. The old "blocked" was the client's
     own inference from progress_step, removed in FE-8. */
  await expect.poll(() => states(page)).toBe("done,done,todo");
  const condition = await expectProgression(page, (c) => c.outcome?.id, "clinical_review_required");
  expect(condition.state).toBe("settled");
});

test("under reduced motion the active element carries no animation", async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  await serve(page, job("running", "author_grounded_rehabilitation_plan"));
  await expect.poll(() => states(page)).toBe("done,current,todo");
  /* The dial draws the active segment's orbit on a canvas; it states the
     motion mode it read from the preference, and "reduced" runs no orbit. */
  await expect(page.locator("[data-generation-dial]")).toHaveAttribute("data-motion", "reduced");
  await context.close();
});

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
for (const [width, height] of [[1280, 617], [911, 512]]) {
test(`continuous instrument and activity stay in place across server transitions ${lang} ${width}x${height}`, async ({ page }) => {
  await page.setViewportSize({ width, height });
  await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
  const payload = job('running', 'assess_patient_context');
  await serve(page, payload);
  await expect.poll(() => states(page)).toBe('current,todo,todo');
  const read = () => page.evaluate(() => Object.fromEntries(
    ['[data-generation-dial]', '#gen-progress-title'].map((selector) => {
      const rect = document.querySelector(selector)!.getBoundingClientRect();
      return [selector, { x: rect.x, y: rect.y, width: rect.width, height: rect.height }];
    }),
  ));
  const original = await read();
  for (const [step, state] of [
    ['author_grounded_rehabilitation_plan', 'done,current,todo'],
    ['repair_rejected_artifact_paths', 'done,done,current'],
  ]) {
    payload.progress_step = step;
    await expect.poll(() => states(page)).toBe(state);
    const current = await read();
    for (const selector of Object.keys(original)) {
      for (const dimension of ['x', 'y', 'width', 'height'] as const) {
        expect(Math.abs(current[selector][dimension] - original[selector][dimension]), `${selector} ${dimension} ${JSON.stringify({ original, current })}`).toBeLessThanOrEqual(1);
      }
    }
  }
});
}
}
