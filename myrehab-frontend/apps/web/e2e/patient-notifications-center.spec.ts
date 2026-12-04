import { expect, test } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * PAGE-046 / NOTIF-002 / NOTIF-003 — the patient notification centre opens the
 * exact current resource, marks read on request, and never presents "read" as a
 * resolution.
 *
 * THE DEFECT. The page listed titles with a "New/Read" word. A notification could
 * not be opened, could not be marked read and had no time. The server's
 * `deep_link` was ignored.
 *
 * Boundary fixture for the list (the local backend currently stores message
 * notifications without deep_link: coord/requests/backend-o1-patient-
 * notification-no-deeplink.md). The mark-read request goes to the route handler,
 * so the test asserts the exact request the page makes.
 */
const notices = [
  { id: 7101, title: "O1 Your rehabilitation plan was updated", message: "O1 Dr Karimova revised week 2: sit-to-stand repetitions changed from 8 to 10.", type: "plan_revised", is_read: false, is_important: true, created_at: "2026-09-17T09:15:00+05:00", deep_link: "/plans/77", category: "plan" },
  { id: 7102, title: "O1 Reminder without a destination", message: "O1 Drink water before your walk.", type: "education_micro", is_read: false, is_important: false, created_at: "2026-09-17T08:00:00+05:00", deep_link: null, category: null },
  { id: 7103, title: "O1 Link the web app has no screen for", message: "O1 Earnings statement", type: "system", is_read: true, is_important: false, created_at: "2026-09-16T08:00:00+05:00", deep_link: "/earnings/ledger/9", category: null },
];

for (const lang of ["en", "ru"] as const) {
  test(`open goes to the exact resource and marks read; no dead links; read is not resolution (${lang})`, async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
    try {
      const page = await context.newPage();
      const reads: string[] = [];
      await page.route("**/patient/notifications?**", (route) =>
        route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ unread: { count: 2 }, important: { count: 1 }, read: { count: 1 }, notifications: notices, total_count: 3, has_more: false }) }),
      );
      await page.route("**/patient/notifications/*/read", (route) => {
        reads.push(new URL(route.request().url()).pathname);
        return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "success" }) });
      });
      await page.route("**/plans/my/current?plan_id=77", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "active", plan: null }) }));

      await page.goto(`${basePath}/dashboard/patient-notifications`, { waitUntil: "domcontentloaded" });
      const plan = page.locator('main li[data-notification-id="7101"]');
      const plain = page.locator('main li[data-notification-id="7102"]');
      const unknown = page.locator('main li[data-notification-id="7103"]');
      await expect(plan).toBeVisible({ timeout: 20_000 });
      await expect(plan.locator("[datetime]")).toHaveCount(1);
      // Only a link the patient app can open is offered.
      await expect(plan.locator("[data-href]")).toHaveAttribute("data-href", "/dashboard/patient-plan?plan=77");
      await expect(plain.locator("[data-href]")).toHaveCount(0);
      await expect(unknown.locator("[data-href]")).toHaveCount(0);
      expect(await page.locator("main").innerText()).not.toMatch(/resolved|решено|hal qilindi|ҳал қилинди/i);

      // Mark as read: one POST to that notification, state flips, counts follow.
      await plain.locator('[data-notification-action="mark-read"]').click();
      await expect.poll(() => reads).toContain("/api/patient/notifications/7102/read");
      // Its only action was Mark as read; none remains.
      await expect(plain.locator("[data-notification-action], [data-href]")).toHaveCount(0);

      // Open: marks read, then the plan screen for that exact plan id.
      await plan.locator("[data-href]").click();
      await expect(page).toHaveURL(/\/dashboard\/patient-plan\?plan=77$/, { timeout: 20_000 });
      expect(reads).toContain("/api/patient/notifications/7101/read");
    } finally {
      await context.close();
    }
  });
}
