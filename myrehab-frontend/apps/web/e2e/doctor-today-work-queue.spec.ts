import { expect, test } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * PAGE-054 — Doctor Today shows the server's actionable queue (GET /doctor/today)
 * with the server's counts, exact-resource links, and an honest failure state.
 *
 * THE GAP. Today never read /doctor/today. On the local stack the doctor had
 * counts.needs_action 8 (plans pending approval) and counts.messages 2 (patient
 * messages) while Today showed none of them.
 */
test("unstubbed: every queue block shows the server's count for the signed-in doctor", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    const queueResponse = page.waitForResponse((r) => r.url().endsWith("/doctor/today"));
    await page.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
    const payload = await (await queueResponse).json();
    const queue = page.getByTestId("doctor-work-queue");
    await expect(queue).toBeVisible({ timeout: 20_000 });
    for (const key of ["needs_action", "plan_reviews", "review_soon", "messages", "follow_ups"]) {
      const expected = typeof payload.counts?.[key] === "number" ? payload.counts[key] : (payload.blocks?.[key] ?? []).length;
      await expect(queue.locator(`[data-block="${key}"] [data-count]`)).toHaveAttribute("data-count", String(expected));
    }
  } finally {
    await context.close();
  }
});

test("links go to the exact resource; an item the web cannot open says so", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "ru");
  try {
    const page = await context.newPage();
    const item = (id: number, extra: Record<string, unknown>) => ({ id, source: "notification", severity: "high", title: "O1 item", reason: "O1 Долгий клинический текст причины, который не должен обрезаться многоточием на рабочем экране врача.", occurred_at: "2026-09-17T10:00:00+05:00", acknowledged: false, ...extra });
    await page.route("**/doctor/today", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          generated_at: "2026-09-17T10:05:00+05:00",
          lookback_hours: 72,
          blocks: {
            needs_action: [item(1, { patient_id: 7, patient_name: "O1 Абдурахмонова-Каримова Дилноза Шавкатовна", deep_link: "/plans/jobs/abc123def", event_type: "plan_pending_approval" })],
            review_soon: [],
            plan_reviews: [],
            follow_ups: [item(3, { patient_id: 7, patient_name: "O1 Abdurakhmonova", deep_link: "/earnings/ledger/9" })],
            messages: [item(2, { patient_id: 7, patient_name: "O1 Abdurakhmonova", deep_link: "/messages/4", severity: "normal" })],
            myhub_brief: { count: 0, items: [] },
          },
          counts: { needs_action: 1, review_soon: 0, plan_reviews: 0, follow_ups: 1, messages: 1, myhub_brief: 0 },
        }),
      }),
    );
    await page.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
    const queue = page.getByTestId("doctor-work-queue");
    await expect(queue).toBeVisible({ timeout: 20_000 });
    await expect(queue.locator('[data-block="needs_action"] [data-list-row] [data-row-action]')).toHaveAttribute("href", "/dashboard/composer?job_id=abc123def");
    await expect(queue.locator('[data-block="messages"] [data-list-row] [data-row-action]')).toHaveAttribute("href", "/dashboard/inbox?patient_id=7");
    await expect(queue.locator('[data-block="follow_ups"] [data-list-row] [data-row-action]')).toHaveCount(0);
    await expect(queue.locator('[data-block="needs_action"] [data-list-row]')).toContainText("многоточием на рабочем экране врача.");
  } finally {
    await context.close();
  }
});

test("a failed queue says so and does not blank Today", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await page.route("**/doctor/today", (route) => route.fulfill({ status: 500, contentType: "application/json", body: "{}" }));
    await page.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
    const queue = page.getByTestId("doctor-work-queue");
    await expect(queue.getByRole("alert")).toContainText("does not mean nothing is waiting", { timeout: 20_000 });
    await expect(queue).not.toContainText("Nothing waiting here.");
    await expect(page.getByRole("link", { name: /patient directory|Open patient directory/i }).first()).toBeVisible();
  } finally {
    await context.close();
  }
});
