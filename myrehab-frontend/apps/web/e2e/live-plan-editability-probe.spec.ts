/**
 * LIVE editability proof on the deployed staging plan screen (real Chrome, no mocks).
 *
 * Runs only against staging (PLAYWRIGHT_BASE_URL=https://staging.uzcure.com) on the
 * synthetic plan job named by PROBE_JOB (doctor 'en'). For each structured section it
 * ADDS an item through the screen, RELOADS and asserts the item is on the server's
 * document, then DELETES it and reloads again — so every claim of persistence is a
 * server round trip, never local state. Phases: a new phase (with its first registry
 * exercise) is added and then deleted; an exercise dose is edited and restored.
 * Never approves or generates. Writes $CAPTURE_DIR/editability/*.png and a JSON log.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { enterWorkspace } from "./support/workspace-entry";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const JOB = process.env.PROBE_JOB ?? "";
const OUT = join(process.env.CAPTURE_DIR ?? "test-results/ux-capture", "editability");
/* PROBE_STEPS=sections,phases,dose,media selects what runs (a QA session outlives ~30 edit+reload cycles). */
const STEPS = new Set((process.env.PROBE_STEPS ?? "sections,phases,dose,media").split(","));

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com") || !JOB, "live staging only, with PROBE_JOB");
test.setTimeout(600_000);

async function signIn(context: BrowserContext) {
  const page = await context.newPage();
  await enterWorkspace(page, "doctor", /\/dashboard/);
  await page.close();
}

async function revision(page: Page): Promise<number> {
  return page.evaluate(async ({ api, job }) => {
    const r = await fetch(`${api}/plans/jobs/${job}`, { credentials: "include" });
    const j = (await r.json()) as { edit_count?: number };
    return j.edit_count ?? -1;
  }, { api: API, job: JOB });
}

async function openPlan(page: Page) {
  await page.goto(`${WEB}/dashboard/composer?job_id=${JOB}`);
  await expect(page.locator("[data-plan-facts]")).toBeVisible({ timeout: 60_000 });
  await page.waitForLoadState("networkidle", { timeout: 30_000 }).catch(() => undefined);
}

const log: Array<Record<string, unknown>> = [];

test("every structured section adds, persists across reload, and deletes", async ({ browser }) => {
  mkdirSync(OUT, { recursive: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  context.setDefaultTimeout(15_000);
  await context.addInitScript(() => { try { localStorage.setItem("uzcure.lang", "en"); } catch { /* ignore */ } });
  await signIn(context);
  const page = await context.newPage();
  await openPlan(page);
  const rev0 = await revision(page);
  log.push({ step: "open", revision: rev0 });

  /* Sections edited through the one SectionEditor grammar: [+ Add] form, save, reload, [Delete] item, confirm, reload. */
  const stamp = `probe ${Date.now()}`;
  const sections: Array<{ id: string; nav: string; fields: Record<string, string>; select?: Record<string, string> }> = [
    { id: "goals", nav: "goals", fields: { text: `Goal ${stamp}` } },
    { id: "meds", nav: "meds", fields: { medication: `Medicine ${stamp}`, dose: "10 mg", time: "morning" } },
    { id: "interactions", nav: "interactions", fields: { title: `Interaction ${stamp}`, description: "Probe description for the persistence proof." } },
    { id: "safety-alerts", nav: "safety", fields: { alert: `Alert ${stamp}`, detail: "Probe detail for the persistence proof." } },
    { id: "diet-recommended", nav: "diet", fields: { category: `Food ${stamp}` } },
    { id: "reassessment", nav: "overview", fields: { value: `Reassessment ${stamp}` } },
  ];
  for (const section of STEPS.has("sections") ? sections : []) {
    await page.locator(`[data-plan-nav="${section.nav}"]`).click();
    const add = page.locator(`[data-edit-add="${section.id}"]`).first();
    await expect(add, `${section.id} add control`).toBeVisible();
    const before = await page.locator(`[data-section-items="${section.id}"] [data-section-item="${section.id}"]`).count();
    await add.click();
    const form = page.locator(`[data-section-form="${section.id}"]`);
    await expect(form).toBeVisible();
    for (const [name, value] of Object.entries(section.select ?? {})) await form.locator(`select[name="${name}"]`).selectOption(value);
    for (const [name, value] of Object.entries(section.fields)) await form.locator(`[name="${name}"]`).fill(value);
    const revBefore = await revision(page);
    await form.locator('button[type="submit"]').click();
    await expect(form).toBeHidden({ timeout: 30_000 });
    await expect(page.locator(`[data-section-items="${section.id}"] [data-section-item="${section.id}"]`)).toHaveCount(before + 1);
    await page.locator(`[data-section-items="${section.id}"]`).screenshot({ path: join(OUT, `${section.id}-added.png`) }).catch(() => undefined);
    await openPlan(page);
    const revAfterAdd = await revision(page);
    await page.locator(`[data-plan-nav="${section.nav}"]`).click();
    await expect(page.locator(`[data-section-items="${section.id}"] [data-section-item="${section.id}"]`), `${section.id} persisted after reload`).toHaveCount(before + 1);
    await expect(page.locator(`[data-section-items="${section.id}"]`)).toContainText(stamp);
    // delete the added item (the one carrying the stamp)
    await page.locator(`[data-delete-toggle="${section.id}"]`).first().click();
    const item = page.locator(`[data-section-item="${section.id}"]`, { hasText: stamp }).first();
    await item.locator(`[data-delete-item="${section.id}"]`).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: /^Delete$/ }).click();
    await expect(dialog).toBeHidden({ timeout: 30_000 });
    await openPlan(page);
    const revAfterDelete = await revision(page);
    await page.locator(`[data-plan-nav="${section.nav}"]`).click();
    await expect(page.locator(`[data-section-items="${section.id}"] [data-section-item="${section.id}"]`), `${section.id} deleted after reload`).toHaveCount(before);
    // an emptied sub-list collapses to one "+ heading" control (compactEmpty), so the wrapper may be gone
    await expect(page.locator(`#${section.nav}`)).not.toContainText(stamp);
    log.push({ step: section.id, before, revBefore, revAfterAdd, revAfterDelete, persisted: revAfterAdd === revBefore + 1 && revAfterDelete === revAfterAdd + 1 });
  }

  /* Cleanup: a probe item left by an interrupted run is deleted through the same controls. */
  if (STEPS.has("cleanup")) {
    for (const section of sections) {
      await page.locator(`[data-plan-nav="${section.nav}"]`).click();
      const leftover = page.locator(`[data-section-item="${section.id}"]`, { hasText: /probe 17\d+/ });
      if (!(await leftover.count())) continue;
      await page.locator(`[data-delete-toggle="${section.id}"]`).first().click();
      await leftover.first().locator(`[data-delete-item="${section.id}"]`).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByRole("button", { name: /^Delete$/ }).click();
      await expect(dialog).toBeHidden({ timeout: 30_000 });
      await openPlan(page);
      log.push({ step: "cleanup", section: section.id, revision: await revision(page) });
    }
  }

  /* Phases: add a phase carrying a registry exercise, reload, delete it, reload. */
  if (STEPS.has("phases")) {
  await page.locator('[data-plan-nav="phases"]').click();
  const phasesBefore = await page.locator("[data-phase-list] [data-phase-index]").count();
  await page.locator('[data-edit-add="phases"]').click();
  await page.locator('[data-choice-option="phase"]').click();
  await expect(page.getByRole("radio", { name: "New phase" }).first()).toBeChecked();
  const addForm = page.locator('[data-phase-add-form="phase"]');
  await addForm.locator('[name="phase_name"]').fill(`Phase ${stamp}`);
  await addForm.locator('[name="weeks"]').fill("2");
  const registry = addForm.locator('input[name="registry"]:not([disabled])').first();
  await expect(registry).toBeVisible({ timeout: 30_000 });
  await registry.check();
  const revP0 = await revision(page);
  await addForm.locator('[data-add-confirm="phase"]').click();
  await expect(addForm).toBeHidden({ timeout: 30_000 });
  await expect(page.locator("[data-phase-list] [data-phase-index]")).toHaveCount(phasesBefore + 1);
  await openPlan(page);
  const revP1 = await revision(page);
  await page.locator('[data-plan-nav="phases"]').click();
  await expect(page.locator("[data-phase-list] [data-phase-index]"), "phase persisted after reload").toHaveCount(phasesBefore + 1);
  await expect(page.locator("[data-phase-list]")).toContainText(stamp);
  await page.locator("[data-phase-list] [data-phase-index]").last().screenshot({ path: join(OUT, "phase-added.png") }).catch(() => undefined);
  await page.locator('[data-delete-toggle="phases"]').click();
  await page.locator(`[data-delete-phase="${phasesBefore}"]`).check();
  await page.locator('[data-phase-delete-form]').screenshot({ path: join(OUT, "phase-delete-form.png") }).catch(() => undefined);
  await page.locator('[data-delete-confirm="phases"]').click();
  await expect(page.locator("[data-phase-delete-form]")).toBeHidden({ timeout: 30_000 });
  await openPlan(page);
  const revP2 = await revision(page);
  await page.locator('[data-plan-nav="phases"]').click();
  await expect(page.locator("[data-phase-list] [data-phase-index]"), "phase deleted after reload").toHaveCount(phasesBefore);
  log.push({ step: "phases", phasesBefore, revP0, revP1, revP2, persisted: revP1 === revP0 + 1 && revP2 === revP1 + 1 });
  }

  /* Exercise dose: edit reps on the first row, reload, restore. */
  if (STEPS.has("dose")) {
  await page.locator('[data-plan-nav="phases"]').click();
  const row = page.locator("[data-exercise-row]").first();
  const dosageBefore = (await row.locator("[data-exercise-dose]").innerText()).trim();
  await row.locator("[data-exercise-edit]").click();
  const doseForm = page.locator("[data-dose-form]").first();
  const reps = doseForm.locator('input[name="reps"]');
  const repsBefore = await reps.inputValue();
  await reps.fill("17");
  await doseForm.locator('button[type="submit"]').click();
  await expect(doseForm).toBeHidden({ timeout: 30_000 });
  await openPlan(page);
  await page.locator('[data-plan-nav="phases"]').click();
  await expect(page.locator("[data-exercise-row]").first().locator("[data-exercise-dose]"), "dose persisted after reload").toContainText("17");
  await page.locator("[data-exercise-row]").first().screenshot({ path: join(OUT, "dose-edited.png") }).catch(() => undefined);
  await page.locator("[data-exercise-row]").first().locator("[data-exercise-edit]").click();
  await page.locator("[data-dose-form]").first().locator('input[name="reps"]').fill(repsBefore);
  await page.locator("[data-dose-form]").first().locator('button[type="submit"]').click();
  await expect(page.locator("[data-dose-form]")).toHaveCount(0, { timeout: 30_000 });
  await openPlan(page);
  await page.locator('[data-plan-nav="phases"]').click();
  const dosageAfter = (await page.locator("[data-exercise-row]").first().locator("[data-exercise-dose]").innerText()).trim();
  log.push({ step: "dose", dosageBefore, dosageAfter, restored: dosageAfter === dosageBefore });
  }

  /* Media: the state line and its controls, as rendered on this job. */
  const media = await page.locator("[data-exercise-row] [data-media-state]").evaluateAll((nodes) => nodes.map((n) => `${n.getAttribute("data-media-state")}: ${(n.textContent || "").trim()}`));
  /* The media controls by role and name, from the accessibility tree. */
  const mediaTrees = await page.locator("[data-exercise-row] [data-media-actions], [data-exercise-row] [data-media-add]").evaluateAll((nodes) => nodes.length);
  const mediaControls: string[] = [];
  for (let index = 0; index < mediaTrees; index += 1) {
    const tree = await page.locator("[data-exercise-row] [data-media-actions], [data-exercise-row] [data-media-add]").nth(index).ariaSnapshot();
    for (const match of tree.matchAll(/- button "([^"]*)"/g)) mediaControls.push(match[1]);
  }
  await page.locator("[data-exercise-row]").first().locator("[data-exercise-video]").screenshot({ path: join(OUT, "media-cell.png") }).catch(() => undefined);
  log.push({ step: "media", media, mediaControls, finalRevision: await revision(page) });

  writeFileSync(join(OUT, `editability-log-${[...STEPS].join("-")}.json`), JSON.stringify(log, null, 1));
  await context.close();
  for (const entry of log) {
    if ("persisted" in entry) expect(entry.persisted, JSON.stringify(entry)).toBe(true);
    if ("restored" in entry) expect(entry.restored, JSON.stringify(entry)).toBe(true);
  }
});
