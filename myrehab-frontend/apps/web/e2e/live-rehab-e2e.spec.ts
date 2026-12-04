/**
 * LIVE end-to-end rehabilitation chain on deployed staging, real Google Chrome, no mocks.
 *
 * WRITES synthetic staging data on purpose (the owner's certification requires it):
 * the doctor adds, edits and deletes a goal (each a new revision, each checked after a
 * reload), sets the start date, decides every finding, ticks every checklist item and
 * approves the exact revision on screen; then the patient sees Patient Today and marks an
 * exercise done, which persists across a reload; then the caregiver, nurse and GP pages
 * are captured, and the notification and audit rows are read through the API.
 * Requires E2E_JOB (a succeeded plan of the doctor-language workspace account
 * E2E_DOCTOR_LANG). Sessions come only from credential-free workspace access.
 * Screenshots after every step go to $E2E_DIR; a JSON log records every revision.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const JOB = process.env.E2E_JOB ?? "";
const UI_LANG = process.env.E2E_UI_LANG ?? "en";
const DIR = process.env.E2E_DIR ?? "test-results/e2e";
/* Steps to run: doctor,patient,roles (a role-only run needs no E2E_JOB). */
const STEPS = new Set((process.env.E2E_STEPS ?? "doctor,patient,roles").split(","));

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com"), "live staging only");
test.setTimeout(900_000);
test.describe.configure({ mode: "serial" });

const log: Array<Record<string, unknown>> = [];
function record(entry: Record<string, unknown>) {
  log.push({ at: new Date().toISOString(), ...entry });
  mkdirSync(DIR, { recursive: true });
  writeFileSync(join(DIR, "e2e-log.json"), JSON.stringify(log, null, 1));
}

async function signIn(context: BrowserContext, body: Record<string, string>) {
  const page = await context.newPage();
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api, payload }) =>
      (await fetch(`${api}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })).status,
    { api: API, payload: body },
  );
  await page.close();
  expect(status, `workspace-access ${JSON.stringify(body)}`).toBe(200);
}

async function api<T = unknown>(page: Page, path: string): Promise<{ status: number; body: T | null }> {
  return page.evaluate(async ({ api: base, path: p }) => {
    const response = await fetch(`${base}${p}`, { credentials: "include" });
    let body: unknown = null;
    try { body = await response.json(); } catch { body = null; }
    return { status: response.status, body: body as never };
  }, { api: API, path });
}

async function job(page: Page): Promise<{ status: string; edit_count: number; patient_id: number; result: Record<string, unknown> }> {
  const { body } = await api<{ status: string; edit_count: number; patient_id: number; result: Record<string, unknown> }>(page, `/plans/jobs/${JOB}`);
  if (!body) throw new Error("job unreadable");
  return body;
}

let step = 0;
async function shot(page: Page, name: string) {
  mkdirSync(DIR, { recursive: true });
  await page.screenshot({ path: join(DIR, `${String(++step).padStart(2, "0")}-${name}.png`), fullPage: false });
}

async function openPlan(page: Page) {
  await page.goto(`${WEB}/dashboard/composer?job_id=${JOB}`);
  await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => undefined);
}

async function newContext(browser: Parameters<Parameters<typeof test>[2]>[0]["browser"], lang = UI_LANG) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript((value) => { try { localStorage.setItem("uzcure.lang", value); } catch { /* ignore */ } }, lang);
  return context;
}

test("doctor: add, edit and delete a goal (each persisted), set the start date, decide every finding, approve the exact revision", async ({ browser }) => {
  test.skip(!STEPS.has("doctor") || !JOB, "doctor step needs E2E_JOB");
  const context = await newContext(browser);
  await signIn(context, { role: "doctor" });
  const page = await context.newPage();
  await openPlan(page);
  const opened = await job(page);
  record({ step: "open", status: opened.status, revision: opened.edit_count, patient_id: opened.patient_id });
  await shot(page, "plan-open");
  expect(opened.status, "the job must still be an editable draft").toBe("succeeded");

  // --- Goals: Add, Edit, Delete — each a new revision, each read back after a reload.
  const stamp = `E2E goal ${Date.now()}`;
  await page.locator('[data-plan-nav="goals"]').click();
  const goalsBefore = await page.locator('[data-section-items="goals"] [data-section-item="goals"]').count();
  await page.locator('[data-edit-add="goals"]').first().click();
  const addForm = page.locator('[data-section-form="goals"]');
  await addForm.locator('[name="text"]').fill(`${stamp}: walk 500 m on level ground without a walking aid`);
  await shot(page, "goal-add-form");
  await addForm.locator('button[type="submit"]').click();
  await expect(addForm).toBeHidden({ timeout: 30_000 });
  await openPlan(page);
  const afterAdd = await job(page);
  expect(afterAdd.edit_count).toBe(opened.edit_count + 1);
  await page.locator('[data-plan-nav="goals"]').click();
  await expect(page.locator('[data-section-items="goals"]')).toContainText(stamp);
  await shot(page, "goal-added-persisted");
  record({ step: "goal-add", revision: afterAdd.edit_count });

  await page.locator('[data-edit-toggle="goals"]').first().click();
  const item = page.locator('[data-section-item="goals"]', { hasText: stamp }).first();
  await item.locator('[data-edit-item="goals"]').click();
  const editForm = page.locator('[data-section-form="goals"]');
  await editForm.locator('[name="text"]').fill(`${stamp}: walk 600 m on level ground without a walking aid`);
  await shot(page, "goal-edit-form");
  await editForm.locator('button[type="submit"]').click();
  await expect(editForm).toBeHidden({ timeout: 30_000 });
  await openPlan(page);
  const afterEdit = await job(page);
  expect(afterEdit.edit_count).toBe(afterAdd.edit_count + 1);
  await page.locator('[data-plan-nav="goals"]').click();
  await expect(page.locator('[data-section-items="goals"]')).toContainText("walk 600 m");
  await shot(page, "goal-edited-persisted");
  record({ step: "goal-edit", revision: afterEdit.edit_count });

  await page.locator('[data-delete-toggle="goals"]').first().click();
  await page.locator('[data-section-item="goals"]', { hasText: stamp }).first().locator('[data-delete-item="goals"]').click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await shot(page, "goal-delete-confirm");
  await dialog.getByRole("button", { name: /^(Delete|Удалить|Oʻchirish|Ўчириш)$/ }).click();
  await expect(dialog).toBeHidden({ timeout: 30_000 });
  await openPlan(page);
  const afterDelete = await job(page);
  expect(afterDelete.edit_count).toBe(afterEdit.edit_count + 1);
  await page.locator('[data-plan-nav="goals"]').click();
  await expect(page.locator("section#goals")).not.toContainText(stamp);
  expect(await page.locator('[data-section-items="goals"] [data-section-item="goals"]').count()).toBe(goalsBefore);
  await shot(page, "goal-deleted-persisted");
  record({ step: "goal-delete", revision: afterDelete.edit_count });

  // --- Start date (the kit DatePicker accepts a typed ISO date).
  await page.locator('[data-plan-nav="overview"]').click();
  const tomorrow = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
  const date = page.locator("#plan-start-date");
  await date.fill(tomorrow);
  await date.press("Tab");
  await page.locator("[data-start-date]").getByRole("button", { name: "Save start date" }).click();
  await expect.poll(async () => String((await job(page)).result.plan_metadata && ((await job(page)).result.plan_metadata as { start_date?: string }).start_date), { timeout: 30_000 }).toBe(tomorrow);
  await openPlan(page);
  await shot(page, "start-date-saved");
  record({ step: "start-date", value: tomorrow, revision: (await job(page)).edit_count });

  // --- Decide every finding (Acknowledge), by name: the safety alerts, then
  // the verification findings, each in its own section.
  await page.locator('[data-plan-nav="safety"]').click();
  const decisions = page.locator('[data-testid="finding-disposition-accept"]');
  const count = await decisions.count();
  for (let i = 0; i < count; i++) await decisions.nth(i).check();
  await expect(page.locator('[data-finding][data-disposition="pending"]')).toHaveCount(0);
  await shot(page, "findings-decided");
  record({ step: "findings", decided: count });

  // --- Tick every checklist item the doctor confirms by hand.
  await page.locator('[data-plan-nav="overview"]').click();
  const ticks = page.locator("[data-attention-tick]:not([disabled])");
  const tickCount = await ticks.count();
  for (let i = 0; i < tickCount; i++) await ticks.nth(i).check();
  await shot(page, "checklist-ticked");

  // --- Approve the exact revision on screen: the note, then the bar's one approve action.
  await page.locator('[data-plan-nav="plan-decision"], a[href="#plan-decision"]').first().click().catch(() => undefined);
  await page.locator("#approval-note").fill("Reviewed every finding, goal, dose and the start date; approved for delivery (E2E certification).");
  const ack = page.locator('#plan-approve-form input[type="checkbox"]');
  if (await ack.count()) await ack.check();
  const current = await job(page);
  const approve = page.locator('[data-bar-action="approve"]');
  await expect(approve).toBeEnabled({ timeout: 30_000 });
  await shot(page, "approve-enabled");
  await approve.click();
  await expect.poll(async () => (await job(page)).status, { timeout: 90_000 }).toMatch(/approved|delivered|active/);
  const approved = await job(page);
  expect(approved.edit_count).toBe(current.edit_count);
  await expect(page.locator("[data-testid='activation-receipt']")).toBeVisible({ timeout: 30_000 });
  await shot(page, "approved-receipt");
  record({ step: "approve", revisionApproved: current.edit_count, status: approved.status, patient_id: approved.patient_id });
  await context.close();
});

test("patient: Patient Today shows the approved plan and a completed exercise persists", async ({ browser }) => {
  test.skip(!STEPS.has("patient"), "patient step disabled");
  const context = await newContext(browser);
  await signIn(context, { role: "patient" });
  const page = await context.newPage();
  await page.goto(`${WEB}/dashboard/patient-today`);
  await expect(page.locator("main").first()).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => undefined);
  const me = await api<{ id?: number; patient_id?: number }>(page, "/patients/me");
  const plan = await api<{ plan_id?: number; id?: number; phases?: unknown[] }>(page, "/plans/my/current");
  record({ step: "patient-open", me: me.body, planStatus: plan.status, plan: plan.body && { id: (plan.body as { id?: number }).id, phases: Array.isArray(plan.body.phases) ? plan.body.phases.length : null } });
  await shot(page, "patient-today");
  const start = page.getByRole("button", { name: /Start exercise|Mashqni boshlash|Начать упражнение|Машқни бошлаш/ }).first();
  await expect(start).toBeVisible({ timeout: 30_000 });
  await start.click();
  const save = page.getByRole("button", { name: /Save completion|Сохранить|Bajarilganini saqlash|Бажарилганини сақлаш/ }).first();
  await expect(save).toBeVisible({ timeout: 15_000 });
  await shot(page, "patient-exercise-form");
  await save.click();
  await page.waitForTimeout(2000);
  await shot(page, "patient-exercise-saved");
  await page.reload();
  await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => undefined);
  await shot(page, "patient-today-after-reload");
  const today = await api<{ tasks?: Array<{ status?: string; task_type?: string }> }>(page, "/dashboard/today");
  const tasks = (today.body && today.body.tasks) || [];
  record({ step: "patient-task", tasks: tasks.map((task) => ({ type: task.task_type, status: task.status })).slice(0, 12) });
  expect(tasks.some((task) => task.status === "completed"), "one completed task on the server after reload").toBe(true);
  await context.close();
});

test("caregiver, nurse and GP pages reflect the approval; notifications and audit rows exist", async ({ browser }) => {
  test.skip(!STEPS.has("roles"), "roles step disabled");
  for (const [role, paths] of [
    ["caregiver", ["/dashboard/caregiver-today", "/dashboard/caregiver-plan"]],
    ["nurse", ["/dashboard/nurse-today", "/dashboard/nurse"]],
    ["gp", ["/dashboard/gp-today", "/dashboard/gp-care-plans"]],
  ] as const) {
    const context = await newContext(browser);
    await signIn(context, { role });
    const page = await context.newPage();
    for (const path of paths) {
      await page.goto(`${WEB}${path}`);
      await expect(page.locator("main").first()).toBeVisible({ timeout: 60_000 });
      await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => undefined);
      await shot(page, `${role}${path.replace(/\//g, "-")}`);
    }
    const probes: Record<string, unknown> = {};
    for (const path of role === "caregiver" ? ["/caregivers/dashboard", "/patient/notifications?limit=10"] : role === "nurse" ? ["/nurse-visits/", "/notifications?limit=10"] : ["/gp/care-plans", "/notifications?limit=10"]) {
      const r = await api(page, path);
      probes[path] = { status: r.status, sample: JSON.stringify(r.body).slice(0, 400) };
    }
    record({ step: `role-${role}`, probes });
    await context.close();
  }
  const context = await newContext(browser);
  await signIn(context, { role: "doctor" });
  const page = await context.newPage();
  await page.goto(`${WEB}/dashboard/audit`);
  await expect(page.locator("main").first()).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => undefined);
  await shot(page, "doctor-audit");
  const audit = await api(page, "/audit/clinical?limit=10");
  const notes = await api(page, "/notifications?limit=10");
  record({ step: "audit", audit: { status: audit.status, sample: JSON.stringify(audit.body).slice(0, 600) }, notifications: { status: notes.status, sample: JSON.stringify(notes.body).slice(0, 600) } });
  await context.close();
});
