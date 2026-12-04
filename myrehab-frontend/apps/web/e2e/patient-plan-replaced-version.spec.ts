import { expect, test } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * NOTIF-005 / FLOW-012 — an old plan link (?plan=<replaced id>) never presents a
 * replaced plan version as the patient's current plan.
 *
 * THE DEFECT (local stack, patient 2): after five approvals, versions 1.0–1.3 kept
 * status "delivered" with is_current_version false, and GET
 * /plans/my/current?plan_id=4 served version 1.3 with no flag. The patient's plan
 * notice for plan 4 therefore opened a replaced plan with its "I have read and
 * understood" and start-date actions, and the page recorded
 * POST /plans/4/delivery/opened against it.
 *
 * Boundary fixture reproducing that exact server pair.
 */
const plan = (id: number, version: number) => ({
  plan_id: id, version_number: version, status: "delivered", is_approved: true, diagnosis: `O1 knee arthroplasty v${version}`,
  condition_name: `O1 knee arthroplasty v${version}`, output_language: "en", phases: [], exercises: [],
});

for (const lang of ["en", "ru"] as const) {
  test(`a replaced version opens as replaced, with no delivery writes, and leads to the current plan (${lang})`, async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
    try {
      const page = await context.newPage();
      const writes: string[] = [];
      page.on("request", (r) => { if (r.method() === "POST" && r.url().includes("/delivery/")) writes.push(r.url()); });
      await page.route("**/plans/my/current**", (route) => {
        const id = new URL(route.request().url()).searchParams.get("plan_id");
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "delivered", plan: id === "4" ? plan(4, 1.3) : plan(5, 1.4) }) });
      });
      await page.route("**/plans/*/delivery**", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ plan_id: 5, status: "delivered", acknowledged_at: null }) }));

      await page.goto(`${basePath}/dashboard/patient-plan?plan=4`, { waitUntil: "domcontentloaded" });
      const replaced = page.locator("main [data-current-plan-id]");
      await expect(replaced).toHaveAttribute("data-current-plan-id", "5", { timeout: 20_000 });
      await expect(page.locator("main")).not.toContainText("v1.3");
      expect(writes.filter((url) => url.includes("/plans/4/")), "the replaced plan recorded delivery activity").toEqual([]);

      await replaced.click();
      await expect(page).toHaveURL(/\/dashboard\/patient-plan$/);
      await expect(page.locator("main [data-current-plan-id]")).toHaveCount(0, { timeout: 20_000 });
      await expect(page.locator("main")).toContainText("v1.4");
    } finally {
      await context.close();
    }
  });
}
