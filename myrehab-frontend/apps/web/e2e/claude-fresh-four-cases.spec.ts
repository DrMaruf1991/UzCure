import { expect, test, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { chooseOption } from "./support/kit-select";
import { enterWorkspace } from "./support/workspace-entry";
import type { PlanCondition } from "../src/lib/plan-condition";

/* FOUR FRESH COMPLEX CASES, ONE CHROME WINDOW, FOUR TABS, AT THE SAME TIME.
 *
 * Owner instruction 2026-10-16: open the four synthetic patients 166-169 on
 * deployed staging, submit the saved complex case bodies (REHAB-CASES-4-
 * LANGUAGES.md, hashes pinned) through the composer, default three_stage
 * strategy, and record what the server states about each job. No approval,
 * no delivery, no second generation. */
const base = process.env.PLAYWRIGHT_BASE_URL ?? "";
const api = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(/\/$/, "");
const onStaging = /^https:\/\/staging\.uzcure\.com\/?$/.test(base) && api === "https://api-staging.uzcure.com/api";
const CASES_PATH = process.env.CLAUDE_CASES_JSON ?? "";
const OUT = process.env.CLAUDE_FOUR_CASES_OUT ?? "";
/* The deployed pair the run is a proof of (the 2026-10-16 13:48 run's pair by default). */
const EXPECT_WEB = process.env.CLAUDE_EXPECT_WEB_BUILD ?? "d0c8fb0863699a53cd675d20fc9ebf1c7c0a7dcb";
const EXPECT_API = process.env.CLAUDE_EXPECT_API_BUILD ?? "7678ae662eb673a41c9380ca736091ee8adec4eb";
/* An identical case body is reused by the server (one plan per input, C6); a
   repeated proof run appends this dated visit line so each submission is a fresh
   admission. The pinned body hash is still checked on the saved case; the submitted
   text's own hash is recorded as body_variant_sha256. */
const VISIT_LINE = process.env.CLAUDE_CASE_VISIT_LINE ?? "";

type Case = { language: string; plan: string; patient_id: number; words: number; body_sha256: string; body: string };
type Row = Record<string, unknown>;

const sha = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");
const nowIso = () => new Date().toISOString();

async function apiGet(page: Page, path: string): Promise<{ status: number; body: unknown }> {
  return page.evaluate(async ({ api, path }) => {
    const response = await fetch(`${api}${path}`, { credentials: "include" });
    let body: unknown = null;
    try { body = await response.json(); } catch { body = null; }
    return { status: response.status, body };
  }, { api, path });
}

function save(name: string, data: unknown) {
  if (!OUT) return;
  writeFileSync(`${OUT}/${name}`, JSON.stringify(data, null, 2) + "\n", "utf8");
}

test("four fresh complex cases on staging, simultaneously, in one Chrome window", async ({ context, page }) => {
  test.skip(!onStaging, "runs only against staging.uzcure.com with its API");
  test.setTimeout(14 * 60_000);
  expect(CASES_PATH, "CLAUDE_CASES_JSON points at the extracted case bodies").not.toBe("");
  expect(OUT, "CLAUDE_FOUR_CASES_OUT names the receipt directory").not.toBe("");
  mkdirSync(OUT, { recursive: true });
  const cases = JSON.parse(readFileSync(CASES_PATH, "utf8")) as Case[];
  expect(cases.map((c) => c.patient_id)).toEqual([166, 167, 168, 169]);
  for (const c of cases) {
    expect(sha(c.body), `case ${c.language} body hash is the pinned one`).toBe(c.body_sha256);
    expect(c.body.split(/\s+/).filter(Boolean).length, `case ${c.language} word count`).toBe(c.words);
  }

  const receipt: Row = { kind: "claude-fresh-four-cases", started_utc: nowIso(), strategy: "three_stage", rows: [] as Row[] };

  /* 1. Identity: the deployed pair, read from the browser's own origin. */
  const readJsonPage = async (url: string) => {
    await page.goto(url, { waitUntil: "domcontentloaded" });
    return JSON.parse(await page.locator("body").innerText()) as Row;
  };
  const build = await readJsonPage(`${base}/build.json?claude=${Date.now()}`);
  const health = await readJsonPage(`${api.replace(/\/api$/, "")}/health`);
  receipt.pair = { web: build, api: health, utc: nowIso() };
  expect(build.commit).toBe(EXPECT_WEB);
  expect(build.dirty).toBe(false);
  expect(health.build).toBe(EXPECT_API);

  /* 2. Enter the passwordless doctor workspace from the sign-in page. */
  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "en"));
  await enterWorkspace(page, "doctor", /\/dashboard/);

  /* 3. Patient bindings: this doctor's roster must hold exactly 166-169. */
  const roster = await apiGet(page, "/doctor-patient/my");
  const rosterRows = (Array.isArray(roster.body) ? roster.body : ((roster.body as { items?: unknown[] })?.items ?? [])) as Row[];
  const rosterIds = rosterRows.map((r) => Number(r.patient_id ?? r.id)).sort((a, b) => a - b);
  receipt.roster = { status: roster.status, patient_ids: rosterIds, row_keys: Object.keys(rosterRows[0] ?? {}) };
  expect(roster.status).toBe(200);
  expect(rosterIds).toEqual([166, 167, 168, 169]);
  const rosterById = new Map(rosterRows.map((r) => [Number(r.patient_id ?? r.id), r]));

  /* 4. Open four tabs, one per patient, and fill each composer with its exact case. */
  const tabs: Array<{ c: Case; tab: Page; row: Row }> = [];
  for (const c of cases) {
    const tab = await context.newPage();
    await tab.addInitScript((lang) => localStorage.setItem("uzcure.lang", lang), c.language);
    await tab.goto(`/dashboard/composer?patient_id=${c.patient_id}`);
    await expect(tab.locator("#composer-patient")).not.toHaveValue("", { timeout: 30_000 });
    const patientValue = await tab.locator("#composer-patient").inputValue();
    const sexValue = await tab.locator("#composer-sex").inputValue().catch(() => null);
    const r = rosterById.get(c.patient_id) ?? {};
    const row: Row = {
      language: c.language, plan: c.plan, patient_id: c.patient_id, words: c.words, body_sha256: c.body_sha256,
      composer_patient_value: patientValue, composer_sex_value: sexValue,
      roster: { language: r.language ?? r.preferred_language ?? r.locale ?? null, sex: r.sex ?? r.gender ?? null,
        birth_year: typeof r.date_of_birth === "string" ? r.date_of_birth.slice(0, 4) : (r.birth_year ?? null),
        clinic_id: r.clinic_id ?? null, doctor_id: r.doctor_id ?? null, has_active_plan: r.has_active_plan ?? r.active_plan_id ?? null },
    };
    expect(String(patientValue), `composer bound to patient ${c.patient_id}`).toMatch(new RegExp(`(^|\\D)${c.patient_id}$`));
    await chooseOption(tab.locator("#composer-language"), c.plan);
    const submitted = VISIT_LINE ? `${c.body.trimEnd()}

${VISIT_LINE}` : c.body;
    row.body_variant_sha256 = sha(submitted);
    row.visit_line = VISIT_LINE || null;
    await tab.locator("#composer-history").fill(submitted);
    row.word_counter = (await tab.getByTestId("composer-word-counter").innerText().catch(() => "")).trim();
    tabs.push({ c, tab, row });
    (receipt.rows as Row[]).push(row);
  }
  save("receipt.json", receipt);

  /* 5. Press Generate in all four tabs within the same second; each must be a
        fresh admission (202, not joined, not reused, not replayed). */
  const admissions = await Promise.all(tabs.map(async ({ c, tab, row }) => {
    const created = tab.waitForResponse((res) => res.request().method() === "POST" && /\/plans\/jobs$/.test(new URL(res.url()).pathname), { timeout: 60_000 });
    row.generate_clicked_utc = nowIso();
    await tab.getByTestId("composer-generate").click();
    const reply = await created;
    const body = (await reply.json().catch(() => null)) as Row | null;
    row.admission = { http: reply.status(), utc: nowIso(), job_id: body?.job_id ?? null, status: body?.status ?? null,
      joined: body?.joined ?? null, reused: body?.reused ?? null, replayed: body?.replayed ?? null, error: reply.status() >= 400 ? body : undefined };
    return { c, tab, row, reply, body };
  }));
  save("receipt.json", receipt);
  for (const a of admissions) {
    expect(a.reply.status(), `${a.c.language}: Generate starts a new job (202)`).toBe(202);
    expect(a.body?.joined, `${a.c.language}: not joined`).not.toBe(true);
    expect(a.body?.reused, `${a.c.language}: not reused`).not.toBe(true);
    expect(a.body?.replayed, `${a.c.language}: not replayed`).not.toBe(true);
    expect(String(a.body?.job_id ?? "")).toMatch(/^[0-9a-f]{32}$/);
  }
  const jobIds = admissions.map((a) => String(a.body?.job_id));
  expect(new Set(jobIds).size, "four distinct job ids").toBe(4);
  for (const a of admissions) await a.tab.goto(`/dashboard/composer?job_id=${a.body?.job_id}`);

  /* 6. Wait on the server's own record for every job (reads spaced; the page polls too). */
  const terminal = /^(succeeded|failed|cancelled|needs_clinician_input|stale|expired)$/;
  const pending = new Set(jobIds);
  const jobs = new Map<string, Row>();
  const deadline = Date.now() + 8 * 60_000;
  while (pending.size && Date.now() < deadline) {
    await page.waitForTimeout(15_000);
    for (const id of [...pending]) {
      const read = await apiGet(page, `/plans/jobs/${id}`);
      if (read.status !== 200 || !read.body) continue;
      const job = read.body as Row;
      const row = (receipt.rows as Row[]).find((r) => (r.admission as Row)?.job_id === id)!;
      row.last_seen = { utc: nowIso(), status: job.status, stage: (job as { current_stage?: unknown }).current_stage ?? null };
      if (terminal.test(String(job.status)) || job.outcome != null) { pending.delete(id); jobs.set(id, job); }
    }
    save("receipt.json", receipt);
  }
  expect([...pending], "every job reached a terminal state inside the observer window").toEqual([]);

  /* 7. Persisted outcome, stages, self-checks, ledger, timing, per-locale projections. */
  const retained = (job: Row) => {
    const result = (job.result ?? {}) as Row; const meta = (result.__meta ?? {}) as Row;
    const usage = (job.stage_usage ?? {}) as Record<string, Row>;
    return {
      job_id: job.job_id, patient_id: job.patient_id, status: job.status, outcome: job.outcome, error_code: job.error_code ?? null,
      generation_strategy: job.generation_strategy, output_language: job.output_language, edit_count: job.edit_count,
      created_at: job.created_at, completed_at: job.completed_at, timing: job.timing, condition: job.condition,
      stage_timeline: job.stage_timeline,
      stage_usage: Object.fromEntries(Object.entries(usage).map(([k, v]) => [k, { physical_calls: v.physical_calls, calls: v.calls, pending_calls: v.pending_calls,
        aborted_calls: v.aborted_calls, latency_ms: v.latency_ms, provider: v.provider ?? null, model: v.model ?? null, cost_is_partial: v.cost_is_partial,
        ledger_snapshot_complete: v.ledger_snapshot_complete, input_tokens: v.input_tokens ?? null, output_tokens: v.output_tokens ?? null }])),
      generation_completion: job.generation_completion, job_self_check: job.self_check, body_self_check: meta.self_check ?? null,
      presentation: meta.presentation ?? null, review_readiness: (job.review as Row)?.readiness ?? null,
      evidence_gaps: result.evidence_gaps ?? null, findings: (result.findings ?? result.doctor_attention ?? null),
      phase_exercise_counts: ((result.phases ?? []) as Row[]).map((p) => ((p.exercises ?? []) as unknown[]).length),
      medication_schedule_count: ((result.medication_schedule ?? []) as unknown[]).length,
      case_fact_count: ((result.case_facts ?? []) as unknown[]).length,
      result_keys: Object.keys(result), projection_sha256: sha(JSON.stringify(result)),
    };
  };
  for (const a of admissions) {
    const id = String(a.body?.job_id); const job = jobs.get(id)!; const row = a.row;
    row.terminal = retained(job);
    writeFileSync(`${OUT}/job-${a.c.language}-${id}.full.json`, JSON.stringify(job, null, 2), "utf8");
    row.projections = {} as Row;
    for (const locale of ["en", "ru", "uz", "uz-cyrl"]) {
      const read = await apiGet(page, `/plans/jobs/${id}?presentation_language=${locale}`);
      const pj = (read.body ?? {}) as Row; const pr = retained(pj);
      (row.projections as Row)[locale] = { http: read.status, view_state: ((pr.presentation ?? {}) as Row).view_state ?? null,
        displayed_language: ((pr.presentation ?? {}) as Row).displayed_language ?? null, not_ready: ((pr.presentation ?? {}) as Row).not_ready ?? null,
        held: ((pr.presentation ?? {}) as Row).held_sentences ?? null, output_language: (pj.result as Row)?.output_language ?? null,
        phase_exercise_counts: pr.phase_exercise_counts, result_keys: pr.result_keys, projection_sha256: pr.projection_sha256 };
      writeFileSync(`${OUT}/job-${a.c.language}-${id}.${locale}.full.json`, JSON.stringify(pj, null, 2), "utf8");
      await page.waitForTimeout(1_500);
    }
    save("receipt.json", receipt);
  }

  /* 8. The deployed doctor screen for each job: rendered condition vs the server's record. */
  for (const a of admissions) {
    const { tab, row, c } = a; const id = String(a.body?.job_id);
    const workspace = tab.getByTestId("plan-workspace");
    const visible = await workspace.isVisible().catch(() => false);
    const browser: Row = { workspace_visible: visible, url: tab.url() };
    if (visible) {
      const condition = JSON.parse((await workspace.getAttribute("data-plan-condition")) ?? "null") as PlanCondition | null;
      browser.plan_condition = condition;
      browser.plan_language = await workspace.getAttribute("data-plan-language").catch(() => null);
      browser.held_sentence_markers = await tab.locator("[data-plan-held-sentence]").count();
      browser.held_sentences_block = await tab.locator("[data-plan-held-sentences]").count();
      browser.technical_stop = await tab.locator("[data-plan-technical-stop]").count();
      browser.strategy_label = await tab.locator("[data-plan-strategy]").count();
      const approve = tab.getByTestId("approve-activate");
      browser.approve_button_count = await approve.count();
      browser.approve_disabled = browser.approve_button_count ? await approve.isDisabled() : null;
      browser.review_contract = await tab.locator("[data-review-contract]").getAttribute("data-review-contract").catch(() => null);
      browser.med_compare = await tab.locator("[data-med-compare]").count();
      browser.med_missing = await tab.locator("[data-med-missing]").count();
      browser.video_elements = await tab.locator('[data-exercise-media][data-media-contract-state="bound"]').count();
      browser.media_cells = await tab.locator("[data-media-cell]").count();
    } else {
      browser.body_excerpt = (await tab.locator("main").innerText().catch(() => "")).slice(0, 600);
    }
    await tab.screenshot({ path: `${OUT}/screen-${c.language}-${id}.png`, fullPage: true });
    row.browser = browser;
    save("receipt.json", receipt);
  }
  receipt.completed_utc = nowIso();
  save("receipt.json", receipt);
});
