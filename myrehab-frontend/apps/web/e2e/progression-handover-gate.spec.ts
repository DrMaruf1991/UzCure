/**
 * The handover, on the gate that actually owns it.
 *
 * Run (local stack, real Chrome):
 *   PLAYWRIGHT_BASE_URL=http://localhost:3000 npx playwright test \
 *     --project=large-desktop e2e/progression-handover-gate.spec.ts --reporter=line
 *
 * WHY THIS FILE EXISTS
 * `DoctorPlanReviewGate` renders the progression overlay while a job is open
 * and the plan once it is not, and the swap happens on the job it holds in
 * state (doctor-plan-review-gate.tsx:479-491). The three-phase rewrite changed
 * WHEN that state moves: the overlay used to hand over on the poll that
 * observed the terminal status, so a doctor saw the outcome for a single frame;
 * it now hands over when the doctor acts. That is a behaviour change to the
 * live doctor flow, made in a file the progression work does not own, and
 * nothing asserted the old timing — so nothing asserted the new one either.
 *
 * Both branches are covered here, because there are two and only one of them
 * had a handover at all. The overlay has its Continue button. The BACKGROUNDED
 * badge had none: a run that settled while minimized left the gate on the
 * progress branch, and the badge that named the outcome did not say it was now
 * the way through. Neither path was driven end to end before this file.
 *
 * The API is stubbed by PATH (never by origin — see e2e/support/local-api.ts
 * for the four specs that shipped inert by binding to the production host), and
 * the payloads are the shapes GET /plans/jobs/{id} really returns.
 */
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";
import { API_GLOB, apiPath } from "./support/local-api";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const JOB_ID = "progressionhandover01";

function bundle(tag: string): Record<string, string> {
  return JSON.parse(
    readFileSync(path.join(__dirname, "..", "src/locales", `${tag}.json`), "utf-8"),
  );
}

type JobPayload = Record<string, unknown>;

/** A job mid-generation, as the endpoint returns one. */
function running(step: string): JobPayload {
  return {
    job_id: JOB_ID,
    status: "running",
    progress_step: step,
    liveness: "live",
    heartbeat_age_seconds: 2,
    attempt_count: 1,
    escalation_reasons: [],
    created_at: "2026-09-04T09:00:00.000Z",
    started_at: "2026-09-04T09:00:01.000Z",
  };
}

/* The plan a delivered run carries. The exercise fields are the ones
   `output_schema.py` declares and `plan_writer.py` reads; `video_url` is `""`
   rather than null because the API's field is `video_url: str = ""` and cannot
   send a null. */
const RESULT = {
  plan_metadata: {
    patient_name: "Handover fixture",
    diagnosis_short: "Rotator cuff repair, six weeks post-operative",
    start_date: "2026-09-08",
    total_duration_weeks: 6,
  },
  verdict: "proceed",
  decision: "proceed",
  is_actionable: true,
  phases: [
    {
      phase_number: 1,
      phase_name: "Protected range",
      duration: "Weeks 1-2",
      goal: "Restore pain-free passive range without loading the repair",
      exercises: [
        {
          name: "Supine passive shoulder flexion",
          sets: 3,
          reps: 12,
          frequency: "Most days",
          days_per_week: 5,
          intensity: "RPE 11-13",
          laterality: "right",
          monitoring: "Watch for swelling that does not settle within an hour",
          progression: "Add one set once twelve repetitions are comfortable",
          regression: "Drop to two sets if swelling returns",
          precautions: "Stop if the joint gives way",
          contraindications: "",
          origin: "registry",
          evidence_source: "Registry",
          evidence_level: "B",
          has_video: false,
          video_url: "",
          media_state: "not_required",
        },
      ],
    },
  ],
};

/** A settled job that produced a plan, with the escalation this stack gives. */
function delivered(): JobPayload {
  return {
    ...running("done"),
    status: "succeeded",
    liveness: "terminal",
    verdict: "proceed",
    is_actionable: true,
    escalation_level: "escalated",
    /* Every one of the 25 delivered plans on the local stack carries these
       four, which is why PLAN READY is unreachable there and the state a real
       delivered run reaches is CLINICAL REVIEW REQUIRED — see
       progression-real-records.spec.ts. Using the real shape here means the
       handover is exercised on the outcome doctors actually meet. */
    escalation_reasons: [
      { code: "invented_fraction_exceeded", count: 1, total: 1 },
      { code: "invented_without_video", count: 1 },
      { code: "ungrounded_invention_withheld", count: 1 },
      { code: "monitoring_bounds_invalid", count: 1 },
    ],
    completed_at: "2026-09-04T09:08:00.000Z",
    has_original_result: false,
    edit_count: 0,
    result: RESULT,
  };
}

async function serveJob(page: Page, first: JobPayload) {
  /* `refuse` is the status the job endpoint answers with instead of the
     payload, and it counts the answers it gave — a refusal must STOP the poll
     loop, so "the count did not move" is how that is observed rather than
     asserted from the component's own state. */
  const box = { payload: first, refuse: null as number | null, reads: 0 };
  await page.addInitScript(() => {
    try {
      localStorage.setItem("myrehab_lang", "en");
    } catch {
      /* storage unavailable — the choice still applies for this session */
    }
  });
  await page.route(API_GLOB, async (route) => {
    const endpoint = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (endpoint === "/auth/session-context")
      return json({
        role: "doctor",
        user_id: 1,
        display_name: "Dr Local",
        current_clinic_slug: "qa",
        workspace_read_only: false,
      });
    if (endpoint === `/plans/jobs/${JOB_ID}`) {
      box.reads += 1;
      if (box.refuse !== null) return json({ detail: "refused" }, box.refuse);
      return json(box.payload);
    }
    if (endpoint === "/plans/jobs") return json({ items: [] });
    if (endpoint === "/doctor-patient/my") return json([]);
    return json({}, 404);
  });
  return box;
}

const overlay = (page: Page) => page.locator('[data-progression-state]');
const planDocument = (page: Page) => page.getByTestId("plan-workspace");

async function openJob(page: Page) {
  await page.goto(`${basePath}/dashboard/composer?job_id=${JOB_ID}`, {
    waitUntil: "domcontentloaded",
  });
  await expect(overlay(page)).toBeVisible({ timeout: 20_000 });
}

test.describe("running -> settled, through the gate the doctor is actually on", () => {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    test(`bounded repair recheck stays in the clinical verification experience (${lang})`, async ({ page }) => {
      await serveJob(page, running('recheck_repaired_artifact_paths'));
      await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), lang);
      await openJob(page);
      await expect(overlay(page)).toHaveAttribute('data-progression-state', 'live');
      await expect(overlay(page)).toContainText(bundle(lang)['prog.work.recheck']);
      await expect(overlay(page)).not.toContainText(/LLM\s*[1234]/);
      await expect(planDocument(page)).toHaveCount(0);
    });
  }

  test("a delivered plan opens without advancing an artificial handover clock", async ({ page }) => {
    test.setTimeout(90_000);
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await page.clock.install();
    await openJob(page);
    /* Frozen at the PAGE's own time. The installed clock runs from install
       and the page reads it; this process's wall clock is not that clock, and
       pausing at it failed ("Cannot fast-forward to the past": measured, the
       page's clock 21 ms ahead of this process's). A second ahead of the
       page's own now is always in its future. */
    await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);
    const reads = box.reads;
    box.payload = delivered();
    // Advance only until the next real poll is dispatched, then leave time frozen.
    // Network/React work can finish, but an extra presentation timer cannot.
    for (let i = 0; i < 60 && box.reads === reads; i += 1) {
      await page.clock.runFor(100);
    }
    expect(box.reads).toBeGreaterThan(reads);
    await expect(planDocument(page)).toBeVisible();
  });

  test("the overlay states the outcome and the plan opens by itself", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await openJob(page);
    await expect(overlay(page)).toHaveAttribute("data-progression-state", "live");
    await expect(planDocument(page)).toHaveCount(0);

    box.payload = delivered();
    /* A PRODUCED PLAN OPENS BY ITSELF. The three-screen contract
       (docs/mandates/2026-09-05-three-screen-doctor-ux-mandate.md, screen 2):
       PLAN READY → the Generated Plan, with nothing to click in between. The
       progression hands over as soon as the delivered result is available.
       An escalated plan is still a plan — the reasons it was flagged are
       listed on the plan screen — so it opens the same way. */
    await expect(overlay(page)).toHaveCount(0, { timeout: 20_000 });
    await expect(planDocument(page)).toBeVisible({ timeout: 20_000 });
    /* Asserted on the OVERVIEW, which the plan screen opens by default. The
       exercise rows are inside the Phases accordion and are `hidden` on first
       paint, so `getByText(...)` matches a node with a zero box — measured
       here, and the reason this assertion names the diagnosis instead. */
    await expect(
      page.getByText("Rotator cuff repair, six weeks post-operative").first(),
    ).toBeVisible();
  });

  test("a run that settles while backgrounded is not stranded on the badge", async ({ page }) => {
    /* Backgrounded, the progression keeps polling; a produced plan hands over
       from the poll whether the card is open or collapsed, so a run that
       settles while the doctor looked away opens the plan the same way. */
    test.setTimeout(120_000);
    const en = bundle("en");
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await openJob(page);

    await page.getByRole("button", { name: en["composer.gen.action.background"] }).click();
    const badge = page.locator("[data-run-badge]");
    await expect(badge).toBeVisible();
    await expect(badge).toContainText(en["composer.gen.bgBadge"]);
    // Polling did not stop when the doctor looked away.
    await expect(badge).toHaveAttribute("data-progression-state", "live");

    box.payload = delivered();
    await expect(badge).toHaveCount(0, { timeout: 20_000 });
    await expect(planDocument(page)).toBeVisible({ timeout: 20_000 });
  });

  /* A REFUSED POLL IS NOT A RUNNING GENERATION, ON THE BADGE EITHER.
     403, 404 and 410 are the server stating something it will keep stating,
     and the loop stops on them for good. The overlay said so; the badge did
     not — it read `read.kind === "refused"` nowhere, so it kept "Generating
     plan…", kept the pulsing dot and kept data-progression-state="live" over a
     job that is gone or out of scope, with nothing left that could ever change
     it (`onSettled` fires from the Continue button alone, and the badge has
     none). A doctor working in another card is left believing a generation is
     in flight, so they do not re-run it and do not escalate.

     Driven for all three refusals because they are one code path (`DEFINITIVE`
     in plan-generation-progress.tsx) and the cost of that path being wrong is
     the same for each. 401 is excluded deliberately: `apiFetch` broadcasts a
     session-ending event on every 401 and the workspace unmounts this view
     before it can render, which is why the component's own comment records the
     401 arm as a fallback rather than a state a doctor reaches here. */
  for (const status of [403, 404, 410]) {
    test(`a backgrounded run refused with ${status} stops claiming to be live`, async ({
      page,
    }) => {
      test.setTimeout(120_000);
      const en = bundle("en");
      const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
      await openJob(page);

      await page.getByRole("button", { name: en["composer.gen.action.background"] }).click();
      const badge = page.locator("[data-run-badge]");
      await expect(badge).toBeVisible();
      await expect(badge).toHaveAttribute("data-progression-state", "live");
      await expect(badge).toContainText(en["composer.gen.bgBadge"]);
      await expect(page.locator("[data-run-badge-live]")).toHaveCount(1);
      expect(
        await badge.getAttribute("data-progression-refused"),
        "a live badge must carry no refusal diagnostic",
      ).toBeNull();

      box.refuse = status;
      await expect(badge).toHaveAttribute("data-progression-state", "refused", {
        timeout: 20_000,
      });

      // What the doctor is now told, and what they are no longer told.
      await expect(badge).toContainText(en["prog.badge.refused"]);
      await expect(badge).toContainText(en["prog.badge.refusedOpen"]);
      await expect(badge).not.toContainText(en["composer.gen.bgBadge"]);
      // The dot is the liveness claim. There is no liveness left to claim.
      await expect(page.locator("[data-run-badge-live]")).toHaveCount(0);
      // The code is a diagnostic, carried and never painted.
      await expect(badge).toHaveAttribute("data-progression-refused", String(status));

      /* AND NOTHING RECOVERS IT, which is why the false claim mattered: the
         poll loop has stopped, so a badge that still said "live" would say it
         for as long as the doctor left the card closed. Held for more than two
         poll intervals, and the request count is read on both sides of the
         wait to show the loop really is dead rather than merely quiet. */
      const readsAtRefusal = box.reads;
      await page.waitForTimeout(5000);
      expect(box.reads, "the loop kept polling an endpoint that refused it").toBe(readsAtRefusal);
      await expect(badge).toHaveAttribute("data-progression-state", "refused");
      await expect(page.locator("[data-run-badge-live]")).toHaveCount(0);

      // The badge and the card now say the same thing about the same server
      // answer, which is the whole point: one click apart, not contradictory.
      await badge.click();
      await expect(page.locator('[data-screen="progress"] [data-progression-refused]')).toHaveCount(1);
      await expect(page.locator('[data-screen="progress"] [data-progression-refused]')).toHaveAttribute("data-progression-refused", String(status));
      const condition = JSON.parse((await page.locator('[data-screen="progress"]').getAttribute("data-progression-condition")) ?? "{}");
      expect(condition.state).toBe("refused");
      expect(condition.refused?.status).toBe(status);
    });
  }
});
