/* The doctor audit's own states, on stubbed API answers: this spec is about what
 * the page says, not about the data behind it. */
import { expect, test, type Page } from "@playwright/test";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

async function signedInDoctor(page: Page, lang: string) {
  await page.addInitScript((value) => localStorage.setItem("myrehab_lang", value), lang);
  await page.route("**/api/auth/session-context", (route) =>
    route.fulfill({ json: { role: "doctor", user_id: 7, full_name: "Doctor", current_clinic_slug: "main", workspace_session: true, csrf_token: "test" } }),
  );
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ json: { id: 7, role: "doctor", full_name: "Doctor", phone: "+998900000000", is_verified: true, specialty: "physical_rehabilitation", specialty_verified: true } }),
  );
  await page.route("**/api/eb-feed/profession", (route) =>
    route.fulfill({ json: { profession: "doctor", specialty: "physical_rehabilitation", specialty_verified: true } }),
  );
  await page.route("**/api/doctor/rewards/audit", (route) => route.fulfill({ json: { audit_status: "no_data" } }));
  /* The shell's unread badge; unstubbed it answers 401 and ends the mocked session. */
  await page.route("**/api/inbox/unread-count", (route) =>
    route.fulfill({ json: { unread_count: 0, unresolved_alert_count: 0, by_severity: {} } }),
  );
}

const activity = (items: { event: string; status: string }[]) => ({
  range: { from: "2026-09-01", to: "2026-09-30", timezone: "Asia/Tashkent" },
  summary: {
    patients_seen: 1, currently_assigned: 1,
    plans_generated: { total: 0, succeeded: 0, needs_clinician_input: 0, failed: 0, cancelled: 0, in_progress: 0, other: 0 },
    plans_approved: 0, teleconsultations_completed: 0,
  },
  items: items.map((item, i) => ({ ...item, at: "2026-09-10T12:00:00+05:00", patient: { id: 1, name: "Aziz Karimov" }, source: { table: "teleconsult_sessions", id: String(i) } })),
  total: items.length, page: 1, limit: 50, total_pages: 1,
});

test("a range the server refuses says so, and offers no retry that would fail again", async ({ page }) => {
  await signedInDoctor(page, "en");
  await page.route("**/api/doctor/audit/activity**", (route) =>
    route.fulfill({ status: 422, json: { detail: "the range is longer than 366 days" } }),
  );
  await page.goto(`${basePath}/dashboard/audit?from=2024-01-01&to=2026-09-30`, { waitUntil: "domcontentloaded" });
  const section = page.getByTestId("doctor-audit-clinical");
  await expect(section).toContainText("Choose a range of up to 366 days that starts before it ends.");
  await expect(section.getByRole("button", { name: "Try again" })).toHaveCount(0);
});

test("every status a doctor's activity carries is translated, not de-snaked English", async ({ page }) => {
  await signedInDoctor(page, "ru");
  const statuses = ["pending", "in_progress", "no_show", "draft", "validated", "expired", "blocked", "inactive",
    "continue", "modify", "pause", "resume", "escalate", "discharge"];
  await page.route("**/api/doctor/audit/activity**", (route) =>
    route.fulfill({ json: activity(statuses.map((status) => ({ event: "teleconsultation", status }))) }),
  );
  await page.goto(`${basePath}/dashboard/audit`, { waitUntil: "domcontentloaded" });
  const cells = page.locator('[data-table-id="doctor-audit-activity"] [data-cell="status"]');
  await expect(cells).toHaveCount(statuses.length);
  const shown = await cells.allTextContents();
  const english = statuses.map((s) => s.replaceAll("_", " ")).map((s) => s.charAt(0).toUpperCase() + s.slice(1));
  expect(shown.filter((text) => english.includes(text.trim()))).toEqual([]);
});
