import { expect, test } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * A DELIVERED plan reaches Patient Today.
 *
 * THE DEFECT (FLOW-001, local stack, real approval): job 919a7099 approved and
 * delivered plan 1. The v2 deliver path makes a plan executable without
 * activating it, and GET /plans/my/active returns ACTIVE plans only, so it
 * answered {status:"no_active_plan", plan:null}, and Patient Today drew the
 * patient's plan day without the plan it belongs to. The page reads
 * /plans/my/current (delivered or active, the plans a patient acts on), the
 * same source Patient Plan uses; today it carries the plan's language, which
 * Today discloses when it differs from the interface.
 *
 * The plan has no stop criteria or emergency action (removed 2026-10-01): a
 * server that still sent them would reach no screen.
 */
const CRITERION = "O1 sudden inability to bear weight on the operated leg, or new calf swelling with pain";

for (const [lang, disclosure] of [["en", "This clinical plan is in Uzbek (Latin script)."], ["ru", "Язык этого клинического плана — узбекский (латиница)."]] as const) {
  test(`delivered plan: Today reads it although /plans/my/active has none, and draws no stop criteria (${lang})`, async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
    try {
      const page = await context.newPage();
      const plan = { plan_id: 501, status: "delivered", output_language: "uz", emergency_stop_criteria: [CRITERION], emergency_action: "O1 Stop the exercise, sit down and call your care team." };
      await page.route("**/dashboard/today", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ has_plan: true, plan_id: 501, plan_status: "delivered", is_paused: false, day_type: "rest", tasks: [], completed: 0, total: 0, streak: 0, progress: { total: 0, completed: 0, percentage: null } }) }));
      await page.route("**/plans/my/active", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "no_active_plan", plan: null }) }));
      await page.route("**/plans/my/current", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "delivered", plan }) }));
      await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      await expect(page.getByTestId("clinical-language-mismatch")).toContainText(disclosure, { timeout: 20_000 });
      await expect(page.locator("main")).not.toContainText(CRITERION);
    } finally {
      await context.close();
    }
  });
}
