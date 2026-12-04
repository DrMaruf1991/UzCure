import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { enterWorkspace } from "./support/workspace-entry";

/* THE ACUTE WARNING ON THE DEPLOYED SCREEN, FOR THE MATRIX'S OWN JOBS.
 *
 * Opens each plan the 40-case staging matrix generated (no new generation) and checks the
 * mandate on the screen: a plan whose record says ACUTE_ACTIVATION_REVIEW shows the acute
 * warning above the plan content; every other plan shows none. Runs only against staging. */
const base = process.env.PLAYWRIGHT_BASE_URL ?? "";
const onStaging = /^https:\/\/staging\.uzcure\.com\/?$/.test(base);
type Job = { job: string; kind: string; lang: string; acute: boolean };
const file = join(__dirname, "fixtures", "acute-ui-jobs.local.json");
const jobs: Job[] = onStaging ? (JSON.parse(readFileSync(file, "utf8")) as Job[]) : [];

test("the acute warning is shown exactly on the acute plans, above the plan", async ({ page }) => {
  test.skip(!onStaging, "runs only against staging.uzcure.com");
  test.setTimeout(40 * 60_000);
  await enterWorkspace(page, "doctor", /\/dashboard/);
  const wrong: string[] = [];
  for (const job of jobs) {
    // A doctor's pace, not a crawler's: one plan every few seconds keeps under the per-user limit.
    await page.waitForTimeout(6_000);
    await page.goto(`/dashboard/composer?job_id=${job.job}`);
    const workspace = page.getByTestId("plan-workspace");
    // Up to two full server throttle windows (the API answers 429 with retry_after_seconds 60).
    await expect(workspace, job.job).toBeVisible({ timeout: 150_000 });
    const warning = workspace.locator('[data-safety-review="ACUTE_ACTIVATION_REVIEW"]');
    const shown = (await warning.count()) > 0;
    if (shown !== job.acute) { wrong.push(`${job.kind}/${job.lang} ${job.job.slice(0, 8)} acute=${job.acute} shown=${shown}`); continue; }
    if (job.acute) {
      // Above the plan: the warning starts before the first phase heading on the page.
      const top = await warning.first().evaluate((el) => el.getBoundingClientRect().top + window.scrollY);
      // The plan's phases section must exist: a missing anchor is a failure, never "above" by default.
      const phases = workspace.locator("[data-plan-section='phases']").first();
      if (!(await phases.count())) { wrong.push(`${job.kind}/${job.lang} no phases section to compare with`); continue; }
      const phaseTop = await phases.evaluate((el) => el.getBoundingClientRect().top + window.scrollY);
      if (!(top < phaseTop)) wrong.push(`${job.kind}/${job.lang} warning not above the plan (${Math.round(top)} vs ${Math.round(phaseTop)})`);
    }
  }
  expect(wrong, wrong.join("\n")).toEqual([]);
});
