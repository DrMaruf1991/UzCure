/**
 * One real generation, in real Chrome, with nothing stubbed anywhere.
 *
 * Signs in through the app's own form, starts a generation against the local
 * backend, opens the run and watches the progression view follow the steps the
 * server actually reports — then asserts it lands on one of the four terminal
 * states. No `page.route`, no invented payload: the API is the local API and
 * the record is a real row.
 *
 * Run (local stack; LLM_FIXTURE_MODE answers every stage locally, so this
 * costs nothing and reaches no vendor). The probe secret is what lets the
 * BACKEND state its own configuration — see the money guard below:
 *   INTERNAL_PROBE_SECRET=$(docker exec myrehab-backend-local printenv CRON_SECRET) \
 *     PLAYWRIGHT_BASE_URL=http://localhost:3000 \
 *     npx playwright test --project=large-desktop \
 *     e2e/progression-unstubbed-run.spec.ts --reporter=line
 *
 * THE PRECONDITION IS ASKED OF THE BACKEND, NOT OF THE OPERATOR.
 * This starts a REAL generation. It used to guard that with
 * `process.env.LLM_FIXTURE_MODE` — the RUNNER's variable, which says only that
 * whoever typed the command believed something. Exported in a shell pointed at
 * a stack that holds provider credentials, it starts and bills a real
 * generation while the assertion above it reads green. So the question is put
 * to the process that would do the spending: `GET /health` with the
 * internal-probe secret makes the backend enumerate its own environment, its
 * own credential inventory and its own provider rows, and the guard passes only
 * when that answer proves nothing can be billed. It fails closed — no secret,
 * a refused probe, a credential present, an environment in which
 * `Settings.validate_fixture_mode` would not permit fixture mode — and it fails
 * before the POST.
 *
 * THE ORDER OF OPERATIONS IS THE OTHER THING THIS FILE GETS RIGHT NOW.
 * It used to POST the job first and then sign in through the form — about
 * fifteen seconds of hydration, fill and redirect. Under LLM_FIXTURE_MODE a
 * generation finishes in roughly twelve, so the composer had already swapped to
 * the finished plan by the time the page opened, `[data-progression-state]`
 * never existed, and the spec failed. As written it could only PASS when the
 * generation was slow or broken: the one observation the report offered was job
 * 10ccbd32, which the real-records output shows as `failed ...
 * code=LLM_UPSTREAM_ERROR`. So the sign-in happens first and the job is started
 * from an already-authenticated page, and the spec asserts it actually watched
 * a RUNNING generation rather than only its outcome.
 *
 * ONE SIGN-IN, NOT TWO. It used to log in twice — once through the API for a
 * bearer token and once through the form for a browser session — and `/auth/login`
 * is rate-limited. Run beside progression-real-records.spec.ts on 2026-09-04 the
 * fourth login in the batch earned a 429 and the browser could not sign in at
 * all. The session is cookie-based (`credentials: "include"`, api.ts:98), so the
 * form login is the only one needed: `page.request` shares the context's cookies
 * and the double-submit CSRF token is read from the cookie the API set, exactly
 * as `apiFetch` does for every mutation the app makes.
 *
 * It does not assert WHICH terminal state: that depends on what the backend
 * does with the case, and asserting a particular outcome here would be
 * asserting the backend rather than the screen. On this stack every delivered
 * plan is escalated, so the state reached is CLINICAL REVIEW REQUIRED — see
 * progression-real-records.spec.ts, which proves that is escalation and not an
 * evidence failure.
 */
import { expect, test, type APIRequestContext } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

/* playwright.config.ts's default, so the page.request calls below carry the
   cookies the app's own sign-in set: a localhost default read the roster
   without them and got 401 against a build calling 127.0.0.1. */
/* No fallback (production network barrier, 2026-09-17). */
const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const PHONE = process.env.LOCAL_DOCTOR_PHONE ?? "+998901234567";
const PASSWORD = process.env.LOCAL_DOCTOR_PASSWORD ?? "LocalDoctor12345";
const TERMINAL = [
  "plan_ready",
  "clinical_review_required",
  "generation_held",
  "technical_failure",
];

/** The origin `apiBase` points at, without the `/api` suffix. */
const origin = new URL(apiBase).origin;
const CSRF_COOKIE = process.env.NEXT_PUBLIC_CSRF_COOKIE_NAME ?? "mr_csrf";

/**
 * The secret that makes `/health` state its own configuration.
 *
 * Detailed health is gated on `settings.CRON_SECRET` presented as
 * `X-Internal-Probe` (health.py:32-48); without it the same route answers three
 * fields that say nothing about spending. Supplying it is what turns this guard
 * from the operator's claim into the backend's answer, so its absence is a
 * refusal to run rather than a fall back to trusting the runner.
 */
const PROBE_SECRET = process.env.INTERNAL_PROBE_SECRET ?? process.env.CRON_SECRET ?? "";

/**
 * The environments in which fixture mode can exist at all.
 *
 * `Settings.validate_fixture_mode` (config.py:1006-1031) refuses to CONSTRUCT a
 * configuration with `LLM_FIXTURE_MODE=true` outside these, so a backend
 * reporting any other environment is definitively not answering generations
 * from fixtures — whatever the runner's environment says.
 */
const FIXTURE_CAPABLE = new Set(["development", "dev", "local", "test", "testing"]);

/**
 * The credentials whose absence is what makes a generation unbillable.
 *
 * `config_contract.secrets` reports presence, never value. `ANTHROPIC_API_KEY`
 * is the one plan generation uses (`llm.any_llm_configured` is derived from it
 * alone, main.py:1642); the other two are listed because a future provider
 * change would spend through them and this guard must not have to be remembered
 * at that point.
 */
const VENDOR_SECRETS = ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_GEMINI_API_KEY"];

type HealthBody = Record<string, unknown>;

function section(body: HealthBody | null, key: string): Record<string, unknown> | null {
  const value = body?.[key];
  return value && typeof value === "object" ? (value as Record<string, unknown>) : null;
}

/**
 * WHY THIS GENERATION COULD BE BILLED, or null when the backend has proven it
 * could not be.
 *
 * Every arm reads the backend's own answer. A null return means the process
 * that would do the spending has stated it holds no vendor credential, has no
 * provider row to fail over to, and is running in an environment where fixture
 * mode is permitted. Anything less — including "I could not get an answer" — is
 * a reason, and a reason means this spec must not spend.
 */
function whyThisCouldBill(body: HealthBody | null): string | null {
  if (!body) {
    return `${origin}/health did not answer the internal probe, so the backend stated nothing`;
  }
  const contract = section(body, "config_contract");
  if (!contract) {
    return (
      `${origin}/health answered the PUBLIC shape, which carries no configuration. Set `
      + "INTERNAL_PROBE_SECRET to the backend's CRON_SECRET so it states its own mode"
    );
  }
  const environment = String(contract.environment ?? "").toLowerCase();
  if (!FIXTURE_CAPABLE.has(environment)) {
    return (
      `the backend reports ENVIRONMENT=${environment || "(unset)"}, in which `
      + "Settings.validate_fixture_mode refuses to construct LLM_FIXTURE_MODE=true — so "
      + "this generation would reach whatever provider is configured"
    );
  }
  const secrets = Array.isArray(contract.secrets) ? contract.secrets : [];
  const present = secrets
    .filter((row): row is { name: string; present: boolean } => {
      const entry = row as { name?: unknown; present?: unknown };
      return typeof entry?.name === "string" && VENDOR_SECRETS.includes(entry.name)
        && entry.present === true;
    })
    .map((row) => row.name);
  if (present.length) {
    return `the backend holds vendor credentials (${present.join(", ")}), so a call could be billed`;
  }
  const llm = section(body, "llm");
  if (llm?.any_llm_configured !== false) {
    return `the backend reports llm.any_llm_configured=${String(llm?.any_llm_configured)}`;
  }
  const providers = section(contract, "providers");
  const rows = providers?.rows;
  if (!Array.isArray(rows) || rows.length > 0) {
    return (
      `the backend has ${Array.isArray(rows) ? rows.length : "an unreadable number of"} `
      + "llm_provider_configs rows, any of which the chain could fail over to"
    );
  }
  return null;
}

/** The detailed health body, or null when the backend would not produce one. */
async function probeHealth(request: APIRequestContext): Promise<HealthBody | null> {
  if (!PROBE_SECRET) return null;
  try {
    const response = await request.get(`${origin}/health`, {
      headers: { "X-Internal-Probe": PROBE_SECRET },
      timeout: 10_000,
    });
    if (!response.ok()) return null;
    return (await response.json()) as HealthBody;
  } catch {
    return null;
  }
}

/**
 * Is there a backend here at all? Only a connection that cannot be made means
 * "no stack"; anything the server answers means there IS one, and then a
 * failure to sign in is a defect rather than an absence — the distinction
 * progression-real-records.spec.ts exists to keep, after a transient blip once
 * turned that spec into a green no-op.
 */
async function stackIsUp(request: APIRequestContext): Promise<boolean> {
  try {
    await request.get(`${origin}/health`, { timeout: 5_000 });
    return true;
  } catch {
    return false;
  }
}

test("a real generation, watched end to end, with nothing stubbed", async ({ page, request }) => {
  test.setTimeout(300_000);

  /* Reachability first, because a skip starts nothing and a machine with no
     stack must stay skippable rather than red. Everything after this line
     happens against a backend that answered. */
  test.skip(!(await stackIsUp(request)), `no backend answered ${origin}/health`);

  // THE MONEY GUARD, BEFORE ANYTHING IS STARTED, AND ANSWERED BY THE BACKEND.
  const reason = whyThisCouldBill(await probeHealth(request));
  expect(
    reason,
    "this spec starts a REAL generation and must not spend. The backend did not prove it "
    + "cannot bill one: " + String(reason),
  ).toBeNull();

  // SIGN IN FIRST, and only once. The browser has to be inside the app before
  // the clock on the generation starts, or the run outlives nothing but its own
  // outcome — and a second login against a rate-limited route is what stopped
  // the browser signing in at all when this ran beside its sibling specs.
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "en"));
  await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
  const phone = page.locator('input[name="phone"]');
  await expect(phone).toBeVisible();
  // The inputs are controlled, so a fill before hydration is discarded.
  await page.waitForTimeout(1500);
  await phone.fill(PHONE);
  await page.locator('input[name="password"]').fill(PASSWORD);
  await expect(phone).toHaveValue(PHONE);
  await page.locator('[data-sign-in-submit]').click();
  await page.waitForURL(/dashboard/, { timeout: 30_000 });

  /* The signed-in browser's own cookies carry the session, and the API's
     double-submit CSRF token is the cookie it set on that login. */
  const cookies = await page.context().cookies();
  const csrf = cookies.find((cookie) => cookie.name === CSRF_COOKIE)?.value ?? "";
  expect(csrf, `the API set no ${CSRF_COOKIE} cookie, so no mutation can be sent`).toBeTruthy();
  const headers = { "X-CSRF-Token": csrf };

  const patients = await page.request.get(`${apiBase}/doctor-patient/my`);
  expect(patients.ok(), "the signed-in session could not read the roster").toBe(true);
  const roster = (await patients.json()) as Array<{ patient_id: number }>;
  test.skip(roster.length === 0, "this doctor has no patients on this stack");

  // ...and only now does the generation begin.
  const started = await page.request.post(`${apiBase}/plans/jobs`, {
    headers,
    data: {
      patient_id: roster[0].patient_id,
      case_history_text:
        "62-year-old male, right rotator cuff repair six weeks ago. Passive range of motion "
        + "0-120 degrees flexion. Pain 3/10 at rest, 5/10 with overhead reach. No red flags.",
      output_language: "en",
      clinician_language: "en",
    },
  });
  expect(started.status()).toBe(202);
  const jobId = ((await started.json()) as { job_id: string }).job_id;
  console.log("job", jobId);

  await page.goto(`${basePath}/dashboard/composer?job_id=${jobId}`, {
    waitUntil: "domcontentloaded",
  });
  const view = page.locator("[data-progression-state]");
  await expect(view).toBeVisible({ timeout: 30_000 });

  const walked: string[] = [];
  let sawLive = false;
  let final = "";
  let finalPhases = 0;
  /* A run that produced a plan shows its terminal state for one 900 ms beat and
     then opens the plan (plan-generation-progress.tsx), so the view is sampled
     well inside that beat, in one DOM read: it unmounts at the hand-over. A
     1500 ms sample missed the beat on a fixture stack that settles in under a
     second, and saw only the run's first live row. */
  for (let poll = 0; poll < 720; poll += 1) {
    const seen = await page.evaluate(() => {
      const el = document.querySelector("[data-progression-state]");
      const count = document.querySelector<HTMLElement>(".plan-dial-count");
      return el
        ? {
            state: el.getAttribute("data-progression-state") ?? "",
            step: el.getAttribute("data-progression-step"),
            placement: el.getAttribute("data-progression-placement"),
            count: (count?.innerText ?? "").trim(),
            phases: document.querySelectorAll("[data-progression-phase]").length,
          }
        : null;
    });
    if (!seen) break;
    const { state, step, placement, count } = seen;
    const row = `${state} step=${step} placement=${placement} ${count}`;
    if (walked[walked.length - 1] !== row) walked.push(row);
    if (state === "live") sawLive = true;
    final = state;
    finalPhases = seen.phases;
    if (state !== "live") break;
    await page.waitForTimeout(250);
  }
  console.log(walked.join("\n"));
  await page.screenshot({ path: "test-results/progression-unstubbed.png", fullPage: true });

  /* IT WATCHED A RUNNING GENERATION, not only the state one had ended in.
     Without this the spec passes on a job that was already over when the page
     opened, which is the shape it shipped in — and then it proves nothing about
     the screen following a healthy run. */
  expect(
    sawLive,
    `the view never showed a live state: the generation settled before the page could `
    + `read it. Observed: ${walked.join(" | ") || "nothing"}`,
  ).toBe(true);
  // ...and it ended on one of the four named states.
  expect(walked.length).toBeGreaterThan(1);
  expect(TERMINAL).toContain(final);
  // Three phases, whichever pipeline the server ran and however it ended, read
  // in the sample that saw the ending (a produced plan opens 900 ms later).
  expect(finalPhases).toBe(3);
});

/**
 * The money guard's own test, because the guard is the only thing between this
 * file and a vendor invoice.
 *
 * Its arms cannot be exercised by pointing the suite at a stack that spends —
 * that is the event being prevented — so they are exercised against the LIVE
 * health answer, mutated one field at a time. The base is real: it is whatever
 * the backend under test just said about itself, so a change to the shape of
 * `/health` fails this rather than silently disarming the guard above.
 */
test("the money guard refuses every answer that does not prove the backend cannot spend", async ({
  request,
}) => {
  test.skip(!(await stackIsUp(request)), `no backend answered ${origin}/health`);
  const live = await probeHealth(request);
  expect(
    live,
    `no detailed /health from ${origin}. Set INTERNAL_PROBE_SECRET to the backend's `
    + "CRON_SECRET (docker exec myrehab-backend-local printenv CRON_SECRET)",
  ).not.toBeNull();
  // The stack this suite actually runs against is one the backend clears.
  expect(whyThisCouldBill(live)).toBeNull();

  const mutate = (edit: (body: HealthBody) => void): HealthBody => {
    const copy = JSON.parse(JSON.stringify(live)) as HealthBody;
    edit(copy);
    return copy;
  };
  const contractOf = (body: HealthBody) => body.config_contract as Record<string, unknown>;

  // No answer at all, and the answer an unauthenticated caller gets. Both are
  // "the backend stated nothing about spending", which is not permission.
  expect(whyThisCouldBill(null)).toContain("did not answer the internal probe");
  expect(
    whyThisCouldBill({ status: "ok", service: "myrehab-backend", build: "unknown" }),
  ).toContain("PUBLIC shape");

  // An environment in which validate_fixture_mode would have refused to build
  // this configuration, so fixture mode cannot be what is answering.
  expect(
    whyThisCouldBill(mutate((body) => {
      contractOf(body).environment = "production";
    })),
  ).toContain("ENVIRONMENT=production");

  // A credential in the process is a call that can be billed, whatever mode
  // anybody believes the backend is in.
  expect(
    whyThisCouldBill(mutate((body) => {
      const secrets = contractOf(body).secrets as Array<{ name: string; present: boolean }>;
      const key = secrets.find((row) => row.name === "ANTHROPIC_API_KEY");
      expect(key, "config_contract.secrets no longer lists ANTHROPIC_API_KEY").toBeTruthy();
      key!.present = true;
    })),
  ).toContain("ANTHROPIC_API_KEY");

  // The backend's own summary of the same fact, read separately so a change to
  // either one alone is caught.
  expect(
    whyThisCouldBill(mutate((body) => {
      (body.llm as Record<string, unknown>).any_llm_configured = true;
    })),
  ).toContain("any_llm_configured=true");

  // A DB-configured provider is a chain the generation could fail over into
  // even with no key in the environment.
  expect(
    whyThisCouldBill(mutate((body) => {
      (contractOf(body).providers as Record<string, unknown>).rows = [{ provider: "anthropic" }];
    })),
  ).toContain("llm_provider_configs rows");
});
