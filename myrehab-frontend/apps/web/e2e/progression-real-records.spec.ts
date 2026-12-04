/**
 * The progression model against the REAL job records in the local database.
 *
 * No stub, no invented payload: this signs in to the running backend, reads
 * every job the doctor owns through GET /plans/jobs/{id}, and asserts that the
 * view and the outcome resolver can account for each one.
 *
 * Run (local stack):
 *   PLAYWRIGHT_BASE_URL=http://localhost:3000 npx playwright test \
 *     --project=large-desktop e2e/progression-real-records.spec.ts --reporter=line
 *
 * WHY THIS EXISTS BESIDE THE STUBBED SPEC
 * The stubbed spec proves the screen behaves correctly given a record. This
 * proves the records the system actually produces are the ones it was designed
 * against — and it has already earned its place: run against the local stack
 * on 2026-09-04 it showed that a real failed job carries `phases: null`,
 * `result: null` and `failure_class: null` while keeping `progress_step`, which
 * is precisely why the phase table places raw steps and why an unclassified
 * stop has a branch of its own.
 *
 * IT SKIPS ONLY WHEN THE STACK IS ABSENT, NOT WHEN IT MISBEHAVES.
 * It used to skip on `!token` — any falsy answer from the login call, for any
 * reason. Run on 2026-09-04 against a backend that curl had reached a minute
 * earlier and playwright-core reached a minute later, it reported `2 skipped`
 * and the suite reported success: a transient blip turned the one spec that
 * asserts on records the system actually produced into a no-op that still read
 * green. The whole value of this file is that it runs.
 *
 * So reachability is decided by a probe of its own, and the two answers are
 * kept apart. `GET /health` refused or unroutable means there is no stack here
 * and the spec is genuinely not applicable — it skips, and stays portable. A
 * stack that answers `/health` and then will not issue a token is a FAILURE,
 * stated as one, because that is a defect and not an absence.
 */
import { expect, test, type APIRequestContext } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";
import { buildProgressionView, placeStep } from "../src/components/uz/progression-phases";
import { heldEvidence, resolveOutcome } from "../src/components/uz/progression-outcome";

/* No fallback (production network barrier, 2026-09-17). */
const apiBase = requireApiBase();
const PHONE = process.env.LOCAL_DOCTOR_PHONE ?? "+998901234567";
const PASSWORD = process.env.LOCAL_DOCTOR_PASSWORD ?? "LocalDoctor12345";
const OUTCOMES = new Set([
  "plan_ready",
  "clinical_review_required",
  "generation_held",
  "technical_failure",
]);

type Row = Record<string, unknown>;

/** The origin `apiBase` points at, without the `/api` suffix. */
const origin = new URL(apiBase).origin;

/**
 * Is there a backend here at all?
 *
 * `/health` is unauthenticated and answers `{"status":"ok"}` on the local
 * stack. Only a connection that cannot be made — no process, wrong port, no
 * route — means "no stack": anything the server answers, including a 503,
 * means there IS one and the spec must run against it and say what it finds.
 */
async function stackIsUp(request: APIRequestContext): Promise<boolean> {
  try {
    await request.get(`${origin}/health`, { timeout: 5_000 });
    return true;
  } catch {
    return false;
  }
}

/**
 * A token, or the reason there is none.
 *
 * Three attempts with a backoff, because one refused login is not evidence that
 * this doctor cannot sign in — and because a single blip is exactly what turned
 * this spec into a silent no-op before. The backoff is what a 429 needs: the
 * login route is rate-limited, and a burst is a real way to earn one.
 */
async function attemptSignIn(
  request: APIRequestContext,
): Promise<{ token: string | null; why: string }> {
  let why = "no attempt was made";
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, 1500 * attempt));
    try {
      const response = await request.post(`${apiBase}/auth/login`, {
        data: { phone: PHONE, password: PASSWORD },
        timeout: 10_000,
      });
      if (!response.ok()) {
        why = `POST /auth/login answered ${response.status()}`;
        continue;
      }
      const body = (await response.json()) as { access_token?: string };
      if (body.access_token) return { token: body.access_token, why: "" };
      why = "POST /auth/login answered 200 with no access_token";
    } catch (error) {
      why = `POST /auth/login threw: ${String(error).slice(0, 200)}`;
    }
  }
  return { token: null, why };
}

/* ONE LOGIN PER WORKER. Four tests signing in independently is a burst against
   a rate-limited route, and the first run of this file earned a 429 on the
   fourth — which is a defect in the spec, not in the stack it is reading. The
   promise is shared so the tests queue behind a single login. */
let session: Promise<{ token: string | null; why: string }> | null = null;

function signIn(request: APIRequestContext) {
  if (!session) session = attemptSignIn(request);
  return session;
}

/**
 * The token, having decided whether a missing one is an absence or a defect.
 *
 * Returns null only when there is no stack; otherwise it fails the test rather
 * than skipping it, so an unreachable backend can never be mistaken for a pass.
 */
async function tokenOrVerdict(request: APIRequestContext): Promise<string | null> {
  const up = await stackIsUp(request);
  if (!up) {
    test.skip(true, `no backend answered ${origin}/health; nothing real to read`);
    return null;
  }
  const { token, why } = await signIn(request);
  expect(
    token,
    `${origin}/health answered, so the stack is up, but this doctor could not sign in: ${why}`,
  ).toBeTruthy();
  return token;
}

test.describe("every real job in the local database is accounted for", () => {
  test("each record resolves to exactly one of the four states, and its step is placed", async ({
    request,
  }) => {
    test.setTimeout(120_000);
    const token = await tokenOrVerdict(request);
    const headers = { Authorization: `Bearer ${token}` };

    const listed = await request.get(`${apiBase}/plans/jobs?limit=50`, { headers });
    expect(listed.ok()).toBe(true);
    const body = (await listed.json()) as { items?: Row[] };
    const items = body.items ?? [];
    expect(items.length, "the local database holds no jobs to read").toBeGreaterThan(0);

    const seen: string[] = [];
    for (const item of items) {
      const id = String(item.job_id);
      const detail = await request.get(`${apiBase}/plans/jobs/${id}`, { headers });
      expect(detail.ok(), id).toBe(true);
      const job = (await detail.json()) as Row;

      // Every step a real record carries is placed. A step this build cannot
      // place would render as a run that had not started.
      const placement = placeStep(job.progress_step as string);
      expect(placement.kind, `${id} step=${String(job.progress_step)}`).not.toBe("unknown");

      const view = buildProgressionView(job);
      expect(view.segments, id).toHaveLength(3);
      expect(view.done, id).toBeLessThanOrEqual(3);

      // A job that is still open has no outcome, and must not be given one.
      // The list legitimately holds live rows — one was mid-generation the
      // first time this ran — so "every record resolves" is a statement about
      // SETTLED records only.
      const outcome = resolveOutcome(job);
      const open = ["queued", "running"].includes(String(job.status));
      if (open) {
        expect(outcome, `${id} is open and must have no outcome`).toBeNull();
      } else {
        expect(outcome, `${id} status=${String(job.status)}`).not.toBeNull();
        expect(OUTCOMES.has(outcome!.id), `${id} -> ${outcome!.id}`).toBe(true);
        // A held run either renders the assessment the record carries or says
        // plainly that the record carries none. Never silence.
        if (outcome!.id === "generation_held" || outcome!.id === "clinical_review_required") {
          expect(["clinical_context_assessment", "clinical_hold", "none"]).toContain(heldEvidence(job).source);
        }
      }

      seen.push(
        `${id.slice(0, 8)} ${String(job.status)} step=${String(job.progress_step)} `
        + `class=${String(job.failure_class)} -> ${outcome ? outcome.id : "live"} ${view.done}/3`
        + `${outcome?.unclassified ? " (unclassified)" : ""}`,
      );
    }
    console.log(seen.join("\n"));
  });

  test("a real unclassified stop is not told the stop says nothing about the patient", async ({
    request,
  }) => {
    test.setTimeout(120_000);
    const token = await tokenOrVerdict(request);
    const headers = { Authorization: `Bearer ${token}` };

    const listed = await request.get(`${apiBase}/plans/jobs?limit=100`, { headers });
    const body = (await listed.json()) as { items?: Row[] };
    const unclassified: string[] = [];
    for (const item of (body.items ?? []).filter((row) => row.status === "failed")) {
      const job = (await (
        await request.get(`${apiBase}/plans/jobs/${String(item.job_id)}`, { headers })
      ).json()) as Row;
      const outcome = resolveOutcome(job)!;
      if (!outcome.unclassified) continue;
      unclassified.push(`${String(item.job_id).slice(0, 8)} ${String(job.error_code)} step=${String(job.progress_step)}`);
      // The record does not say what stopped this run, so the screen does not
      // say the stop is not about the patient. Measured 2026-09-04: every one
      // of these is UNEXPECTED_ERROR with failure_class null, and most of them
      // crashed inside safety_interpretation, safety_evidence or evidence —
      // the stages that read the patient.
      expect(job.failure_class ?? null, String(item.job_id)).toBeNull();
      expect(outcome.body.key, String(item.job_id)).toBe(
        "prog.state.technicalFailureBodyUnclassified",
      );
      expect(outcome.body.fallback).not.toContain("says nothing about the patient");
    }
    /* AN EMPTY SET IS NOT A PASS. Every assertion above is inside the loop and
       behind `if (!outcome.unclassified) continue`, so with no matching row the
       body never runs and this test reports success while proving nothing — the
       same green no-op the silent `test.skip` was removed from this file for.
       Its two siblings already guard their sets (`items.length` and
       `delivered.length`); this one did not. A cleared database, a changed
       status vocabulary, or these rows ageing past `limit=100` is a reason not
       to pass quietly.
       Nor is it a failure of the screen: the rows this reads (the incumbent
       pipeline's UNEXPECTED_ERROR stops) were only ever in the owner's local
       database. The P3-T10 stack starts empty and its three-call fixture
       pipeline does not stop that way, so there it SKIPS, saying why. */
    test.skip(
      unclassified.length === 0,
      "no unclassified stop on this stack to read (those records were only in the owner's local database copy), so this test asserts nothing here",
    );
    console.log(`unclassified stops on this stack (${unclassified.length})`);
    for (const row of unclassified) console.log(row);
  });

  test("every real record that produced a plan opens as PLAN READY, escalated or not", async ({
    request,
  }) => {
    /* THE STOP THIS TEST KEEPS OUT. Measured 2026-09-04, every one of the 25
       plans this stack had produced carried escalation reasons
       (invented_fraction_exceeded, invented_without_video, ...), and the
       progress screen routed each of them to "Clinical review required": a
       finished plan was never announced as ready, and the doctor met a fourth
       stop between the progress screen and the plan. A plan that exists opens
       as the plan; its escalation reasons are listed in the plan's review
       column (rg-ov-reasons) and gate the decision there. */
    const token = await tokenOrVerdict(request);
    const headers = { Authorization: `Bearer ${token}` };
    const listed = await request.get(`${apiBase}/plans/jobs?limit=100`, { headers });
    const body = (await listed.json()) as { items?: Row[] };
    const delivered = (body.items ?? []).filter((row) =>
      ["succeeded", "approving", "approved", "rejected"].includes(String(row.status)),
    );
    expect(delivered.length, "no job on this stack produced a plan").toBeGreaterThan(0);

    const tally: Record<string, number> = {};
    for (const item of delivered) {
      const job = (await (
        await request.get(`${apiBase}/plans/jobs/${String(item.job_id)}`, { headers })
      ).json()) as Row;
      const outcome = resolveOutcome(job)!;
      tally[outcome.id] = (tally[outcome.id] ?? 0) + 1;
      expect(outcome.id, String(item.job_id)).toBe("plan_ready");
    }
    console.log("delivered plans by outcome:", JSON.stringify(tally));
  });

  test("a real failed record keeps its step and carries no phases and no result", async ({
    request,
  }) => {
    test.setTimeout(120_000);
    const token = await tokenOrVerdict(request);
    const headers = { Authorization: `Bearer ${token}` };

    const listed = await request.get(`${apiBase}/plans/jobs?limit=50`, { headers });
    const body = (await listed.json()) as { items?: Row[] };
    const failed = (body.items ?? []).filter((item) => item.status === "failed");
    test.skip(failed.length === 0, "no failed job on this stack to read");

    const detail = await request.get(`${apiBase}/plans/jobs/${String(failed[0].job_id)}`, {
      headers,
    });
    const job = (await detail.json()) as Row;
    // The three facts the whole design rests on, read off a real record:
    expect(job.phases ?? null).toBeNull(); // mark_failed writes no result_json
    expect(job.result ?? null).toBeNull(); // ...so there are no server phases
    expect(String(job.progress_step ?? "")).not.toBe(""); // ...and the step survives
    // So the step alone must be able to say where the run stopped, and it does.
    const view = buildProgressionView(job);
    expect(view.segments.some((segment) => segment.state === "stopped")).toBe(true);
    expect(heldEvidence(job).source).toBe("none");
  });
});
