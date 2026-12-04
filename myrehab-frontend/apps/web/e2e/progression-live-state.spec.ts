/**
 * The live progression view in a real browser, driven by the real durable state.
 *
 * Run (local stack, real Chrome):
 *   PLAYWRIGHT_BASE_URL=http://localhost:3000 npx playwright test \
 *     --project=large-desktop e2e/progression-live-state.spec.ts --reporter=line
 *
 * WHY THE JOB ENDPOINT IS DRIVEN FROM THE TEST
 * The four behaviours this has to prove — refresh, reconnect, timeout, retry —
 * are all statements about what the screen does with a PARTICULAR durable
 * record: a heartbeat that has gone stale, an attempt that was resumed after a
 * worker died, a poll that never arrives. None of those can be produced on
 * demand by running a generation, and waiting for one to happen is not a test.
 * So the page, its bundle, its hydration, its polling loop and its rendering
 * are all the real thing in real Chrome, and the one thing under the test's
 * control is the answer GET /plans/jobs/{id} gives — which is exactly the
 * contract this screen is being held to.
 *
 * Every payload below is the shape the API really returns for that state:
 * `progress_step` survives `mark_failed` and is overwritten by `cancel`;
 * `liveness`/`heartbeat_age_seconds` come from the job row; `result` on a
 * needs_clinician_input job is the ClinicalSafetyInterpretation dump that
 * `mark_needs_clinician_input` persists.
 */
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { locale, progression } from "./support/progression";
import { asServed } from "./support/server-phases";
import { planRunCopy } from "../src/lib/plan-run-copy";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const JOB_ID = "progressionlivejob01";
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;

function bundle(tag: string): Record<string, string> {
  return JSON.parse(
    readFileSync(path.join(__dirname, "..", "src/locales", `${tag}.json`), "utf-8"),
  );
}

type JobPayload = Record<string, unknown>;

/** A running job, mid-generation, exactly as the endpoint returns one. */
function running(step: string, extra: JobPayload = {}): JobPayload {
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
    ...extra,
  };
}

/**
 * Serve the composer's API from a box the test can change between assertions.
 * Returns the setter; the SPA picks the new answer up on its next poll.
 */
async function serveJob(page: Page, first: JobPayload, language = "en") {
  /* `offline` is a poll that never arrives; `refuse` is the server ANSWERING
     with a status — 401, 403, 404, 410 — which the screen must not report as a
     run that is still going. `reads` counts the polls the job endpoint served,
     so a test can prove the loop stopped rather than merely that the wording
     changed. */
  const box = { payload: first, offline: false, refuse: 0, reads: 0 };
  await page.addInitScript((value) => {
    try {
      localStorage.setItem("myrehab_lang", value);
    } catch {
      /* storage unavailable — the choice still applies for this session */
    }
/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
  }, language);
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const endpoint = url.pathname.replace(/^\/api/, "");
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
      if (box.offline) return route.abort("failed");
      if (box.refuse) {
        return json({ detail: `refused with ${box.refuse}` }, box.refuse);
      }
      return json(asServed(box.payload));
    }
    if (endpoint === "/plans/jobs") return json({ items: [] });
    if (endpoint === "/doctor-patient/my") return json([]);
    return json({}, 404);
  });
  return box;
}

function dialog(page: Page) {
  return page.locator('[data-progression-state]');
}

function phaseRow(page: Page, id: string) {
  return page.locator(`[data-progression-phase="${id}"]`);
}

/** The state the screen states for one phase row, in its own vocabulary (DialSegmentState). */
async function phaseState(page: Page, id: string) {
  return (await progression(page)).rows.list.find((row) => row.id === id)?.state ?? null;
}
const expectPhase = (page: Page, id: string, state: string, timeout?: number) =>
  expect.poll(() => phaseState(page, id), { timeout }).toBe(state);

async function openJob(page: Page) {
  await page.goto(`${basePath}/dashboard/composer?job_id=${JOB_ID}`, {
    waitUntil: "domcontentloaded",
  });
  await expect(dialog(page)).toBeVisible({ timeout: 20_000 });
}

/** What the dial prints in its centre: phases done over phases drawn. */
async function count(page: Page) {
  return (await page.locator("[data-dial-count]").innerText()).trim();
}

test.describe("refresh reconstructs the run from the record", () => {
  test("a reload of a mid-run generation rebuilds the same phases, and moving on rebuilds the new ones", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await openJob(page);

    // Phase 2 is running: the plan is being written from retrieved evidence.
    await expect(dialog(page)).toHaveAttribute("data-progression-state", "live");
    await expectPhase(page, "understanding", "done");
    await expectPhase(page, "constructing", "current");
    await expectPhase(page, "verifying", "todo");
    expect(await count(page)).toBe("1/3");

    // A full reload keeps nothing client-side. The same record must rebuild
    // the same view — the previous build's high-water mark could not survive
    // this, so the screen and the server disagreed after every refresh.
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(dialog(page)).toBeVisible({ timeout: 20_000 });
    await expectPhase(page, "constructing", "current");
    expect(await count(page)).toBe("1/3");

    // The server moves the run on; a reload reads THAT, not what was on screen.
    box.payload = running("verify_complete_artifact");
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(dialog(page)).toBeVisible({ timeout: 20_000 });
    await expectPhase(page, "constructing", "done");
    await expectPhase(page, "verifying", "current");
    expect(await count(page)).toBe("2/3");
    await expect(dialog(page)).toHaveAttribute("data-progression-step", "verify_complete_artifact");
  });
});

test.describe("reconnect: a dropped poll is not a dead generation", () => {
  test("the last record stays on screen, the status is said to be unreadable, and the server wins on recovery", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await openJob(page);
    await expectPhase(page, "constructing", "current");
    expect(await count(page)).toBe("1/3");

    // The network goes away. Nothing new has been stated, so nothing moves —
    // and the screen must not imply the generation died.
    box.offline = true;
    await expect(page.locator('[data-progression-unread="true"]')).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.locator('[data-progression-unread="true"]')).toHaveText(
      bundle("en")["prog.unreadable"],
    );
    expect(await count(page)).toBe("1/3");
    await expect(dialog(page)).toHaveAttribute("data-progression-state", "live");

    // It comes back, and the run has moved on underneath. The screen takes the
    // server's answer, not the one it was holding.
    box.payload = running("verify_complete_artifact");
    box.offline = false;
    await expectPhase(page, "verifying", "current", 20_000);
    expect(await count(page)).toBe("2/3");
    await expect(page.locator('[data-progression-unread="true"]')).toHaveCount(0);
  });
});

test.describe("a refusal is not a dropped poll", () => {
  /* A poll that could not be READ and a job that is GONE or REFUSED were the
     same state: `if (!response.ok) { setFailedToRead(true) }`, rendering "The
     status could not be read just now. The generation is still running on the
     server." and retrying every 2s for ever. For a 404 or a 403 that sentence
     is simply false, and it is the screen inventing a claim about server state
     — the exact thing this view's own contract forbids. It matters more since
     the overlay stopped handing over by itself: a doctor whose session expires
     mid-run would sit in front of a modal saying the run continues, for ever,
     while every poll was refused. */
  /* 401 IS NOT IN THIS LIST, AND THE REASON IS WORTH STATING. `apiFetch`
     broadcasts a session-ending event on any 401 (api.ts:108) and the session
     provider flips the whole workspace to signed-out, so the overlay unmounts
     before its own refusal branch can render — the screen never gets to say
     anything about the run at all, which is the right answer for an expired
     session. The 401 arm of `refusalCopy` is the fallback for a caller that
     does not go through that broadcast, and the test below asserts what a
     doctor whose session expires mid-run ACTUALLY sees. */
  for (const [status, key] of [
    [403, "prog.refused.forbidden"],
    [404, "prog.refused.gone"],
    [410, "prog.refused.gone"],
  ] as const) {
    test(`a ${status} is stated as what the server said, and the loop stops`, async ({ page }) => {
      test.setTimeout(120_000);
      const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
      await openJob(page);
      await expectPhase(page, "constructing", "current");

      box.refuse = status;
      const refusal = page.locator("[data-progression-refused]");
      await expect(refusal).toBeVisible({ timeout: 20_000 });
      await expect(refusal).toHaveAttribute("data-progression-refused", String(status));
      await expect(refusal).toHaveText(bundle("en")[key]);
      // ...and the false sentence is NOT on screen.
      await expect(page.locator('[data-progression-unread="true"]')).toHaveCount(0);
      await expect(page.getByText(bundle("en")["prog.unreadable"])).toHaveCount(0);

      // The loop stopped: no further read of the job endpoint arrives. 2s is
      // the poll interval, so five seconds is two polls that did not happen.
      const settledAt = box.reads;
      await page.waitForTimeout(5000);
      expect(box.reads, "the screen kept polling an endpoint that refused it").toBe(settledAt);

      // Cancel is gone: it would send a request to the endpoint that has just
      // refused this one. "Run in background" stays, because it is a local
      // action and the only way out of a modal scrim for a mouse user.
      await expect(
        page.getByRole("button", { name: bundle("en")["composer.gen.action.cancel"] }),
      ).toHaveCount(0);
      await expect(
        page.getByRole("button", { name: bundle("en")["composer.gen.action.background"] }),
      ).toBeVisible();
    });
  }

  test("a session that expires mid-run never leaves the run reported as continuing", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
    await openJob(page);
    await expectPhase(page, "constructing", "current");

    box.refuse = 401;
    // The overlay goes, because the whole workspace has been told the session
    // ended. What must NEVER survive is the sentence that says the generation
    // is still running on the server, over a job the server just refused.
    await expect(dialog(page)).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByText(bundle("en")["prog.unreadable"])).toHaveCount(0);
    await expect(page.locator('[data-progression-unread="true"]')).toHaveCount(0);
  });

  test("a 429 and a 500 are still unreadable polls, and the loop keeps asking", async ({ page }) => {
    /* The other half of the distinction, and the reason it is not "any non-ok
       status": a rate limit or a server error is the server failing to answer a
       question whose subject may well still be executing. */
    test.setTimeout(120_000);
    for (const status of [429, 500] as const) {
      const box = await serveJob(page, running("author_grounded_rehabilitation_plan"));
      await openJob(page);
      box.refuse = status;
      await expect(page.locator('[data-progression-unread="true"]')).toBeVisible({
        timeout: 20_000,
      });
      await expect(page.locator('[data-progression-unread="true"]')).toHaveText(
        bundle("en")["prog.unreadable"],
      );
      await expect(page.locator("[data-progression-refused]")).toHaveCount(0);
      const before = box.reads;
      await page.waitForTimeout(5000);
      expect(box.reads, `${status} must not stop the poll`).toBeGreaterThan(before);
      // ...and the last record the server gave is still on screen, unmoved.
      expect(await count(page)).toBe("1/3");
    }
  });
});

test.describe("timeout: a run nothing is executing, and a run the watchdog stopped", () => {
  test("a stale heartbeat is reported and never acted on, and the watchdog's stop is a technical failure", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(
      page,
      running("author_grounded_rehabilitation_plan", { liveness: "stuck", heartbeat_age_seconds: 420 }),
    );
    await openJob(page);
    // Reported: no worker holds this row. The screen says so and keeps the
    // phases the record states — it does not decide the run has died.
    // Scoped to the view: Next's route announcer is also role=alert.
    await expect(dialog(page).getByRole("alert")).toHaveText(bundle("en")["prog.stalled"]);
    expect(await count(page)).toBe("1/3");
    await expect(dialog(page)).toHaveAttribute("data-progression-state", "live");

    // PLAN_V2_OUTCOME_TIMEOUT_SECONDS fires. `mark_failed` keeps the step, so
    // the record still names the phase the run was in.
    box.payload = {
      ...running("author_grounded_rehabilitation_plan"),
      status: "failed",
      liveness: "terminal",
      error_code: "JOB_TIMEOUT",
      error_message: "Generation exceeded 900s.",
      failure_class: "transient",
      completed_at: "2026-09-04T09:15:01.000Z",
    };
    await expect(dialog(page)).toHaveAttribute("data-progression-state", "technical_failure", {
      timeout: 20_000,
    });
    const en = bundle("en");
    await expect(page.locator('[data-progression-outcome="technical_failure"]')).toContainText(
      en["prog.state.technicalFailure"],
    );
    await expect(page.locator('[data-progression-outcome="technical_failure"]')).toContainText(
      en["prog.phase.constructing"],
    );
    // Polling has stopped, and the outcome is still on screen rather than
    // having flashed past for one frame.
    await expect(dialog(page)).toBeVisible();
  });
});

test.describe("waiting for the AI service: the v2 engine's backoff is not a stall", () => {
  /* The v2 engine (jobs/ai_service_wait.py move_to_waiting) answers a provider
     outage by sending the job back to `queued` with progress_step
     `waiting_for_ai_service`, heartbeat cleared, every completed call kept,
     and claims it again after 15 s doubling to 300 s. With no heartbeat the
     record reads liveness "stuck" (job_repo.liveness_of), so before this the
     screen printed "Nothing is executing this generation right now." over a
     run the server resumes by itself, and the step was one it "cannot name". */
  const waiting = (): JobPayload => ({
    ...running("waiting_for_ai_service"),
    status: "queued",
    liveness: "stuck",
    heartbeat_age_seconds: null,
    // phases_for keeps the furthest phase the episode's ledger reached.
    phases: [
      { id: "understanding", state: "done", started_at: "2026-09-04T09:00:02.000Z", completed_at: "2026-09-04T09:00:40.000Z" },
      { id: "constructing", state: "active", started_at: "2026-09-04T09:00:41.000Z", completed_at: null },
      { id: "verifying", state: "pending", started_at: null, completed_at: null },
    ],
  });
  for (const tag of LOCALES) {
    test(`it is said as waiting, resuming automatically with completed work kept, in ${tag}`, async ({ page }) => {
      test.setTimeout(120_000);
      const box = await serveJob(page, waiting(), tag);
      await openJob(page);
      const words = bundle(tag);
      await expect(dialog(page)).toHaveAttribute("data-progression-state", "waiting");
      const notice = page.locator('[data-progression-waiting="ai_service"]');
      await expect(notice).toContainText(words["prog.waiting.title"]);
      await expect(notice).toContainText(words["prog.waiting.body"]);
      // Not a stall, and not a step this build cannot name.
      await expect(page.getByText(words["prog.stalled"])).toHaveCount(0);
      await expect(page.getByText(words["prog.line.unplaceable"])).toHaveCount(0);
      const condition = await progression(page);
      expect(condition.state).toBe("waiting");
      expect(condition.placement).toBe("lifecycle");
      expect(condition.notice).toEqual({ kind: "waiting", text: locale("prog.waiting.body") });
      // The completed phase stays completed; nothing is reset.
      await expectPhase(page, "understanding", "done");
      // Still cancellable: the job is queued.
      await expect(page.getByRole("button", { name: words["composer.gen.action.cancel"] })).toBeVisible();

      // The server claims it again: the notice gives way to the running phase.
      box.payload = running("author_grounded_rehabilitation_plan", { attempt_count: 2 });
      await expect(dialog(page)).toHaveAttribute("data-progression-state", "live", { timeout: 20_000 });
      await expect(notice).toHaveCount(0);
    });
  }
});

test.describe("retry: a run that lost its worker and came back", () => {
  test("the resumed run says so, claims no phase it has not re-reported, and then reports one", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(
      page,
      running("resuming_after_restart", { attempt_count: 2, liveness: "live" }),
    );
    await openJob(page);
    const en = bundle("en");
    await expect(dialog(page)).toHaveAttribute("data-progression-placement", "lifecycle");
    await expect(page.getByText(en["prog.resumed"])).toBeVisible();
    let condition = await progression(page);
    expect(condition.restoring).toBe(true);
    expect(condition.notice).toEqual({ kind: "restoring", text: locale("prog.resumed") });
    // Between the interruption and the next report the record names no phase,
    // so none is claimed. Inventing one here would assert progress nobody made.
    expect(await count(page)).toBe("0/3");
    expect(condition.rows.list.some((row) => row.state === "current")).toBe(false);
    expect(condition.centre).toEqual(locale("prog.line.resuming"));
    await expect(page.locator("[data-progression-centre]")).toHaveText(en["prog.line.resuming"]);

    box.payload = running("assess_patient_context", { attempt_count: 2 });
    await expectPhase(page, "understanding", "current", 20_000);
    expect(await count(page)).toBe("0/3");
    // Once a phase is reported the interruption notice gives way, and the run
    // still says it continued after an interruption.
    condition = await progression(page);
    expect(condition.resumed).toBe(true);
    await expect(dialog(page).getByText(planRunCopy.en.factRecovered, { exact: true })).toBeVisible();
  });
});

test.describe("the four terminal states", () => {
  test("a finished run opens the plan by itself, with no frame drawn in between", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("verify_complete_artifact"));
    await openJob(page);

    await page.evaluate(() => {
      const w = window as unknown as { __states: string[] };
      w.__states = [];
      new MutationObserver(() => {
        const state = document.querySelector("[data-progression-state]")?.getAttribute("data-progression-state");
        if (state) w.__states.push(state);
      }).observe(document.body, { subtree: true, attributes: true, childList: true, attributeFilter: ["data-progression-state"] });
    });
    box.payload = {
      ...running("done"),
      status: "succeeded",
      liveness: "terminal",
      verdict: "proceed",
      escalation_level: "routine",
      completed_at: "2026-09-04T09:08:00.000Z",
      // The phase list a real three-layer run publishes.
      phases: [
        { id: "assess_patient_context", index: 0, label_key: "generation.phase.assess_patient_context", label_default: "assess patient context", state: "done", physical_calls: 1 },
        { id: "author_grounded_rehabilitation_plan", index: 1, label_key: "generation.phase.author_grounded_rehabilitation_plan", label_default: "author grounded rehabilitation plan", state: "done", physical_calls: 1 },
        { id: "verify_complete_artifact", index: 2, label_key: "generation.phase.verify_complete_artifact", label_default: "verify complete artifact", state: "done", physical_calls: 4 },
      ],
      result: { plan_metadata: { diagnosis_short: "Post-TKR rehab" }, phases: [] },
    };
    // A produced plan opens as the plan, with nothing to click and no frame
    // drawn in between (2666cb39; three-screen mandate, screen 2).
    await page.locator('[data-screen="plan"]').waitFor({ state: "visible", timeout: 20_000 });
    await expect(dialog(page)).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as { __states: string[] }).__states)).not.toContain("plan_ready");
  });


  test("an acute hold is GENERATION HELD, names the clinical reason, and says what the record does not carry", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("assess_patient_context"));
    await openJob(page);
    const en = bundle("en");
    // A three-layer run: layer 1 is the phase, and it is where it holds.
    await expectPhase(page, "understanding", "current");

    box.payload = {
      ...running("assess_patient_context"),
      status: "failed",
      liveness: "terminal",
      // `CandidateHeld` — and the backend classifies this code as nothing at
      // all, so failure_class is genuinely null on the wire.
      error_code: "CANDIDATE_HELD:acute_risk_unresolved",
      error_message: "The rehabilitation plan was held for clinical review.",
      failure_class: null,
      completed_at: "2026-09-04T09:02:00.000Z",
    };
    await expect(dialog(page)).toHaveAttribute("data-progression-state", "generation_held", {
      timeout: 20_000,
    });
    await expect(page.locator('[data-progression-outcome="generation_held"]')).toContainText(
      en["prog.state.generationHeld"],
    );
    // The clinical reason the backend gave, and where it stopped.
    await expect(page.getByText(en["prog.held.acuteRiskUnresolved"])).toBeVisible();
    await expect(page.locator('[data-progression-outcome="generation_held"]')).toContainText(
      en["prog.phase.understanding"],
    );
    await expectPhase(page, "understanding", "blocked");
    // And the honest statement that the record carries nothing further: the
    // interpretation behind this hold goes to failure_trace_json, which
    // JobStatusResponse does not carry.
    await expect(page.locator('[data-progression-detail="none"]')).toBeVisible();
    await expect(page.getByText(en["prog.held.noEvidence"])).toBeVisible();
  });

  test("a run held for clinician input is CLINICAL REVIEW REQUIRED and renders the assessment verbatim", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const box = await serveJob(page, running("assess_patient_context"));
    await openJob(page);
    const en = bundle("en");

    box.payload = {
      ...running("clinical_context_review"),
      status: "needs_clinician_input",
      liveness: "terminal",
      verdict: "insufficient_information",
      is_actionable: false,
      escalation_level: "escalated",
      escalation_reasons: [{ code: "clinical_interpretation_insufficient" }],
      completed_at: "2026-09-04T09:03:00.000Z",
      result: {
        artifact_type: "clinical_context_assessment",
        planning_timeframe: "unclear",
        context_as_of: null,
        generation_context_usable: false,
        interpretation_sufficient: false,
        requires_immediate_review: false,
        required_clinician_inputs: [
          "Current resting blood pressure before activity progression.",
        ],
        clinical_data_conflicts: [
          "Admission BP 200/110 and discharge BP 130/80 belong to different times",
        ],
        risks: [
          {
            risk: "Falls during unsupervised gait practice",
            rationale: "Recorded orthostatic drop and no supervision at home",
            evidence_query_ids: ["q1"],
          },
        ],
        contraindications: ["No resisted loading of the operated limb"],
        monitoring_boundaries: ["Stop if systolic drops below 100 mmHg"],
      },
    };
    await expect(dialog(page)).toHaveAttribute(
      "data-progression-state",
      "clinical_review_required",
      { timeout: 20_000 },
    );
    await expect(page.locator('[data-progression-outcome="clinical_review_required"]')).toContainText(
      en["prog.state.clinicalReviewRequired"],
    );
    // The server's own sentences, as it wrote them.
    await expect(
      page.getByText("Admission BP 200/110 and discharge BP 130/80 belong to different times"),
    ).toBeVisible();
    await expect(
      page.getByText("Current resting blood pressure before activity progression."),
    ).toBeVisible();
    await expect(
      page.getByText(
        "Falls during unsupervised gait practice — Recorded orthostatic drop and no supervision at home",
      ),
    ).toBeVisible();
    await expect(page.getByText("Stop if systolic drops below 100 mmHg")).toBeVisible();
    // `cancel` and `mark_needs_clinician_input` overwrite the step, so the
    // record no longer names a phase and the screen does not invent one.
    await expect(page.locator('[data-progression-outcome]')).toContainText(
      en["prog.stoppedUnnamed"],
    );
  });
});

test.describe("the hold panel prints every statement the assessment made", () => {
  test("two identical contraindications both render, and neither is silently dropped", async ({
    page,
  }) => {
    /* WHAT THIS ASSERTS: a statement the assessment made twice is printed
       twice. The server can legitimately state one twice — two clinicians
       entered it, or two rules reached it — and folding, de-duplicating or
       dropping a line of a contraindication list on a hold panel is the one
       display defect on this screen that could reach a patient decision.
       Falsified by de-duplicating `strings()`/`risks()` in
       progression-outcome.ts: the counts below go to 1 and this fails.

       WHAT IT DOES NOT ASSERT, said plainly because it used to claim
       otherwise: the React KEY at progression-held-detail.tsx:100 is unguarded,
       here and everywhere. This test previously stood on
       `expect(duplicateKeyWarnings).toEqual([])` — React's "Encountered two
       children with the same key" console report — and that assertion could not
       fail in the configuration the repo runs. Measured on this tree:

         $ grep -c "two children with the same key" \
             node_modules/react-dom/cjs/react-dom-client.production.js
         0
         $ grep -c "two children with the same key" \
             node_modules/react-dom/cjs/react-dom-client.development.js
         1

       react-dom 19.2.8 emits that report from the development build only, and
       playwright.config.ts:21 runs `npm run build` for its webServer — so under
       `npm run test:e2e` the guard was green on the defect and only red when a
       hand-started `next dev` happened to be behind PLAYWRIGHT_BASE_URL.

       Nor can the key be reached through the DOM instead. Duplicate keys lose a
       child during RECONCILIATION of a CHANGED list, and this list never
       changes: polling stops the moment the job reaches a terminal status
       (plan-generation-progress.tsx:266), the once-a-second `now` tick
       re-renders the identical array, and React's first pass matches those
       children by index while the keys agree, so it never builds the map where
       a duplicate key is lost. There is no gesture on this screen that edits
       the list, and inventing a payload transition the product cannot produce
       would assert against state no doctor can reach. The keying is therefore
       correct-by-review and stated as unguarded rather than covered by a test
       that passes for the wrong reason. */
    test.setTimeout(120_000);
    const repeated = "No resisted loading of the operated limb";
    const box = await serveJob(page, running("assess_patient_context"));
    await openJob(page);

    box.payload = {
      ...running("clinical_context_review"),
      status: "needs_clinician_input",
      liveness: "terminal",
      verdict: "insufficient_information",
      escalation_level: "escalated",
      escalation_reasons: [{ code: "clinical_interpretation_insufficient" }],
      completed_at: "2026-09-04T09:03:00.000Z",
      result: {
        artifact_type: "clinical_context_assessment",
        // The server can legitimately state one twice: two clinicians entered
        // it, or two rules reached it.
        contraindications: [repeated, repeated],
        risks: [
          { risk: "Falls", rationale: "Orthostatic drop", evidence_query_ids: [] },
          { risk: "Falls", rationale: "Orthostatic drop", evidence_query_ids: [] },
        ],
      },
    };
    await expect(dialog(page)).toHaveAttribute(
      "data-progression-state",
      "clinical_review_required",
      { timeout: 20_000 },
    );
    await expect(
      page.getByText(repeated, { exact: true }),
      "the assessment stated this contraindication twice and the panel must print it twice",
    ).toHaveCount(2);
    await expect(
      page.getByText("Falls — Orthostatic drop", { exact: true }),
      "the assessment stated this risk twice and the panel must print it twice",
    ).toHaveCount(2);
  });
});

test.describe("the terminal states are named in all four languages", () => {
  for (const tag of LOCALES) {
    test(`GENERATION HELD reads in ${tag}`, async ({ page }) => {
      test.setTimeout(120_000);
      const box = await serveJob(page, running("verify_complete_artifact"), tag);
      await openJob(page);
      box.payload = {
        ...running("verify_complete_artifact"),
        status: "failed",
        liveness: "terminal",
        error_code: "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required",
        error_message: "Clinical safety review is required before rehabilitation generation.",
        failure_class: "clinical",
        completed_at: "2026-09-04T09:06:00.000Z",
      };
      const words = bundle(tag);
      await expect(dialog(page)).toHaveAttribute("data-progression-state", "generation_held", {
        timeout: 20_000,
      });
      const panel = page.locator('[data-progression-outcome="generation_held"]');
      await expect(panel).toContainText(words["prog.state.generationHeld"]);
      await expect(panel).toContainText(words["prog.state.generationHeldBody"]);
      await expect(panel).toContainText(words["prog.phase.verifying"]);
      // The reason is the backend's own, resolved in this language.
      await expect(page.getByText(words["composerRefusedSafetyImmediateReview"])).toBeVisible();
      // Every phase row is in this language too.
      await expect(phaseRow(page, "understanding")).toContainText(words["prog.phase.understanding"]);
      await expect(phaseRow(page, "constructing")).toContainText(words["prog.phase.constructing"]);
    });
  }
});
