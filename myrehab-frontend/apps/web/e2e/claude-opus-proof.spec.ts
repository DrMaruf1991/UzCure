import { expect, test, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { chooseOption } from "./support/kit-select";
import { enterWorkspace } from "./support/workspace-entry";

/* ONE OPUS PROOF JOB ON STAGING (owner budget: ≤ 3 physical requests).
 *
 * After the candidate engine is deployed (vendor decision recorded, Claude
 * schema-guided ASSESS/AUTHOR), one three_stage generation for patient 166
 * with the pinned English case plus a dated visit line (an identical input
 * is reused by the server, 200 not 202). The job read must state
 * provider_selection effective=anthropic, substituted=false, and the stages
 * served schema-guided; the ledger is read from the database afterwards. */
const base = process.env.PLAYWRIGHT_BASE_URL ?? "";
const api = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(/\/$/, "");
const onStaging = /^https:\/\/staging\.uzcure\.com\/?$/.test(base) && api === "https://api-staging.uzcure.com/api";
const CASES_PATH = process.env.CLAUDE_CASES_JSON ?? "";
const OUT = process.env.CLAUDE_OPUS_PROOF_OUT ?? "";
const EXPECT_API = process.env.CLAUDE_EXPECT_API_BUILD ?? "";
type Row = Record<string, unknown>;
const sha = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");

async function apiGet(page: Page, path: string) {
  return page.evaluate(async ({ api, path }) => {
    const r = await fetch(`${api}${path}`, { credentials: "include" });
    let body: unknown = null; try { body = await r.json(); } catch { body = null; }
    return { status: r.status, body };
  }, { api, path });
}

test("one Opus-served three_stage generation on staging states its vendor decision", async ({ page }) => {
  test.skip(!onStaging, "runs only against staging.uzcure.com with its API");
  test.setTimeout(12 * 60_000);
  mkdirSync(OUT, { recursive: true });
  const cases = JSON.parse(readFileSync(CASES_PATH, "utf8")) as Array<{ language: string; plan: string; patient_id: number; body: string; body_sha256: string }>;
  const c = cases.find((x) => x.language === "en")!;
  expect(sha(c.body)).toBe(c.body_sha256);
  const visit = `Visit ${new Date().toISOString().slice(0, 16).replace("T", " ")}.`;
  const text = `${c.body}\n${visit}`;
  const receipt: Row = { kind: "claude-opus-proof", started_utc: new Date().toISOString(), patient_id: c.patient_id, base_body_sha256: c.body_sha256, submitted_sha256: sha(text), visit_line: visit };

  await page.goto(`${api.replace(/\/api$/, "")}/health`, { waitUntil: "domcontentloaded" });
  const health = JSON.parse(await page.locator("body").innerText()) as Row;
  receipt.api_build = health.build;
  if (EXPECT_API) expect(health.build).toBe(EXPECT_API);

  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "en"));
  await enterWorkspace(page, "doctor", /\/dashboard/);
  await page.goto(`/dashboard/composer?patient_id=${c.patient_id}`);
  await expect(page.locator("#composer-patient")).not.toHaveValue("", { timeout: 30_000 });
  await chooseOption(page.locator("#composer-language"), c.plan);
  await page.locator("#composer-history").fill(text);
  const created = page.waitForResponse((res) => res.request().method() === "POST" && /\/plans\/jobs$/.test(new URL(res.url()).pathname), { timeout: 60_000 });
  await page.getByTestId("composer-generate").click();
  const reply = await created;
  const accepted = (await reply.json().catch(() => null)) as Row | null;
  receipt.admission = { http: reply.status(), job_id: accepted?.job_id ?? null, joined: accepted?.joined, reused: accepted?.reused, replayed: accepted?.replayed };
  writeFileSync(`${OUT}/receipt.json`, JSON.stringify(receipt, null, 2));
  expect(reply.status(), "fresh admission").toBe(202);
  expect(accepted?.joined).not.toBe(true); expect(accepted?.reused).not.toBe(true);
  const jobId = String(accepted?.job_id);
  await page.goto(`/dashboard/composer?job_id=${jobId}`);

  const terminal = /^(succeeded|failed|cancelled|needs_clinician_input|stale|expired)$/;
  let job: Row | null = null;
  const deadline = Date.now() + 8 * 60_000;
  while (Date.now() < deadline) {
    await page.waitForTimeout(15_000);
    const read = await apiGet(page, `/plans/jobs/${jobId}`);
    if (read.status !== 200 || !read.body) continue;
    const j = read.body as Row;
    receipt.last_seen = { utc: new Date().toISOString(), status: j.status, provider_selection: j.provider_selection ?? null };
    writeFileSync(`${OUT}/receipt.json`, JSON.stringify(receipt, null, 2));
    if (terminal.test(String(j.status)) || j.outcome != null) { job = j; break; }
  }
  expect(job, "the job settled inside the observer window").not.toBeNull();
  writeFileSync(`${OUT}/job-${jobId}.full.json`, JSON.stringify(job, null, 2));
  const selection = (job!.provider_selection ?? null) as Row | null;
  receipt.terminal = { status: job!.status, outcome: job!.outcome, error_code: job!.error_code ?? null, timing: job!.timing,
    locale_states: (job!.generation_completion as Row | undefined)?.locale_states ?? null, provider_selection: selection,
    stage_usage: Object.fromEntries(Object.entries((job!.stage_usage ?? {}) as Record<string, Row>).map(([k, v]) => [k, { physical_calls: v.physical_calls, latency_ms: v.latency_ms }])),
    self_check: (job!.self_check as Row | undefined)?.consistent ?? null, blockers: ((job!.review as Row | undefined)?.readiness as Row | undefined)?.blockers ?? null };
  for (const locale of ["en", "ru", "uz", "uz-cyrl"]) {
    const read = await apiGet(page, `/plans/jobs/${jobId}?presentation_language=${locale}`);
    writeFileSync(`${OUT}/job-${jobId}.${locale}.full.json`, JSON.stringify(read.body, null, 2));
    await page.waitForTimeout(1_500);
  }
  const workspace = page.getByTestId("plan-workspace");
  receipt.browser = { workspace_visible: await workspace.isVisible().catch(() => false),
    vendor_label: await page.locator("[data-plan-provider]").count(), approve_disabled: await page.getByTestId("approve-activate").isDisabled().catch(() => null),
    task_reasons: await page.locator("[data-review-task-reason]").count() };
  await page.screenshot({ path: `${OUT}/screen-${jobId}.png`, fullPage: true });
  receipt.completed_utc = new Date().toISOString();
  writeFileSync(`${OUT}/receipt.json`, JSON.stringify(receipt, null, 2));
  expect(selection, "the job states its vendor decision").not.toBeNull();
  expect(selection!.effective, "served by the configured vendor").toBe("anthropic");
  expect(selection!.substituted).toBe(false);
  expect(Object.keys((selection!.stage_problems ?? {}) as Row).sort()).toEqual(["assess_patient_context", "author_grounded_rehabilitation_plan"]);
});
