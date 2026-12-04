/* PAGE-002 / PAGE-003 / PAGE-008 / PAGE-020: what the system and clinic
 * administrator screens say must be what the API measured.
 *
 * Boundary-mocked with payloads copied from the local API on 17 September 2026
 * (evidence/opus-4/api/probe-*.json), so the exact-value oracle below compares the
 * rendered cells with the numbers the backend actually returns. */
import { expect, test, type Page } from "@playwright/test";
import { chooseOption } from "./support/kit-select";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/* GET /admin/analytics/timeseries?weeks=12: labels and generated_at verbatim from the
   local API; the counts are varied so a shifted or swapped column cannot pass. */
const ADMIN_TIMESERIES = {
  weeks: ["Jun 29", "Jul 06", "Jul 13", "Jul 20", "Jul 27", "Aug 03", "Aug 10", "Aug 17", "Aug 24", "Aug 31", "Sep 07", "Sep 14"],
  new_users: [0, 3, 0, 1, 0, 0, 12, 0, 0, 0, 2, 7],
  plans_generated: [0, 0, 1, 0, 0, 4, 0, 0, 0, 0, 0, 5],
  generated_at: "2026-09-17T09:46:17.324791Z",
  /* backend 5b77dcf7: the bucket dates and the calendar they are in. */
  week_starts: ["2026-06-29", "2026-07-06", "2026-07-13", "2026-07-20", "2026-07-27", "2026-08-03", "2026-08-10", "2026-08-17", "2026-08-24", "2026-08-31", "2026-09-07", "2026-09-14"],
  time_zone: "Asia/Tashkent",
};

async function asRole(page: Page, role: string, locale: string, handlers: Record<string, (url: URL) => unknown>) {
  await page.addInitScript((code) => localStorage.setItem("uzcure.lang", code), locale);
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^.*\/api/, "");
    if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role, user_id: 7, current_clinic_slug: "default" } });
    const handler = handlers[path];
    return route.fulfill({ json: handler ? handler(url) : {} });
  });
}

test.describe("platform analytics", () => {
  for (const [locale, header, month] of [["ru", "Новые пользователи", /июн/], ["uz-Cyrl", "Янги фойдаланувчилар", /июн|Июн/], ["en", "New users", /Jun/]] as const) {
    test(`weeks read in ${locale} and every cell equals the API value`, async ({ page }) => {
      await asRole(page, "admin", locale, { "/admin/analytics/timeseries": () => ADMIN_TIMESERIES });
      await page.goto(`${basePath}/dashboard/admin-analytics`, { waitUntil: "domcontentloaded" });
      const table = page.locator("table").first();
      await expect(table.locator("thead")).toContainText(header);
      const rows = table.locator("tbody tr");
      await expect(rows).toHaveCount(12);
      const cells = await rows.evaluateAll((trs) => trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.textContent?.trim() ?? "")));
      cells.forEach(([week, users, plans], i) => {
        expect(Number(users), `row ${i} new users`).toBe(ADMIN_TIMESERIES.new_users[i]);
        expect(Number(plans), `row ${i} plans`).toBe(ADMIN_TIMESERIES.plans_generated[i]);
        if (locale !== "en") expect(week, `row ${i} week label is not the backend's English label`).not.toBe(ADMIN_TIMESERIES.weeks[i]);
      });
      expect(cells[0][0]).toMatch(month);
      expect(cells[0][0]).toMatch(/29/);
      await expect(page.getByRole("note").filter({ hasText: "Asia/Tashkent" })).toBeVisible();
    });
  }

  test("without week_starts the backend label is kept; no date is computed in the browser", async ({ page }) => {
    const { week_starts: _dates, time_zone: _zone, ...older } = ADMIN_TIMESERIES;
    void _dates; void _zone;
    await asRole(page, "admin", "ru", { "/admin/analytics/timeseries": () => older });
    await page.goto(`${basePath}/dashboard/admin-analytics`, { waitUntil: "domcontentloaded" });
    await expect(page.locator("table tbody tr").first().locator("td").first()).toHaveText("Jun 29");
  });
});

test.describe("system audit log", () => {
  const event = (i: number, severity: string, status: string) => ({
    audit_id: `0f8c2d4e-0000-4000-8000-00000000000${i}`,
    timestamp: `2026-09-17T0${i}:15:00Z`,
    action_type: "plan_generation",
    status,
    severity,
    model_name: "fixture-model-v1",
    requires_review: severity === "warning",
    latency_seconds: 41.2,
  });

  test("names its real source, filters through the URL, and exposes no write or clinical-text path", async ({ page }) => {
    const requested: string[] = [];
    await asRole(page, "admin", "en", {
      "/admin/audit/events": (url) => {
        requested.push(url.search);
        const severity = url.searchParams.get("severity");
        const events = severity === "critical" ? [event(2, "critical", "failed")] : [event(1, "info", "completed"), event(2, "critical", "failed"), event(3, "warning", "pending_review")];
        return { total_events: 3, warnings_on_page: 1, critical_events: 1, page: 1, limit: 50, events };
      },
    });
    const detailCalls: string[] = [];
    page.on("request", (request) => { if (/\/audit\/logs\//.test(request.url())) detailCalls.push(request.url()); });

    await page.goto(`${basePath}/dashboard/admin-audit?trail=ai`, { waitUntil: "domcontentloaded" });
    await expect(page.locator("main")).toContainText("Plan-generation events recorded by the AI audit service");
    await expect(page.getByRole("tab", { name: "Plan generation" })).toHaveAttribute("aria-selected", "true");
    await expect(page.locator("main")).not.toContainText("No governed audit events have been recorded yet.");
    await expect(page.locator("table tbody tr")).toHaveCount(3);

    await chooseOption(page.getByLabel("Severity"), "critical");
    await expect(page).toHaveURL(/severity=critical/);
    await expect(page.locator("table tbody tr")).toHaveCount(1);
    await expect(page.locator("table tbody tr").first()).toContainText("Failed or rejected");
    expect(requested.at(-1)).toContain("severity=critical");

    await page.reload({ waitUntil: "domcontentloaded" });
    // The kit Select is a listbox trigger, not a native <select>: it states the
    // chosen severity as its text.
    await expect(page.getByLabel("Severity")).toHaveText("Failed or rejected");
    await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => undefined);

    await page.goto(`${basePath}/dashboard/admin-audit?trail=ai`, { waitUntil: "domcontentloaded" });
    const first = page.locator("table tbody tr").first();
    await first.getByRole("button", { name: "Details" }).click();
    await expect(page.locator("main")).toContainText("fixture-model-v1");
    await expect(page.locator("main")).toContainText("0f8c2d4e-0000-4000-8000-000000000001");
    await expect(page.locator("main").getByRole("button", { name: /Delete|Edit|Mark reviewed|Review/ })).toHaveCount(0);
    expect(detailCalls, "the detail endpoint returns clinical text and is never requested").toEqual([]);
  });

  test("a clinic administrator is refused without a request for events", async ({ page }) => {
    let asked = false;
    await asRole(page, "clinic_admin", "en", { "/admin/audit/events": () => { asked = true; return {}; } });
    await page.goto(`${basePath}/dashboard/admin-audit`, { waitUntil: "domcontentloaded" });
    await expect(page.getByText("This workspace is not available for your role.")).toBeVisible();
    expect(asked).toBe(false);
  });
});

test("user management names the family doctor role and can filter by it", async ({ page }) => {
  await asRole(page, "admin", "ru", {
    "/admin/users/management": () => ({
      summary: { total_users: 1, active_users: 1, invited_users: 0, suspended_users: 0 },
      users: [{ id: 6, full_name: "O4 Bahodir Normatov-Xoʻjayev", phone: "+998907740406", role: "gp", status: "active", is_active: true }],
      pagination: { total: 1, page: 1, limit: 25, total_pages: 1 },
    }),
  });
  await page.goto(`${basePath}/dashboard/admin-users-mgmt`, { waitUntil: "domcontentloaded" });
  const row = page.getByRole("row", { name: "O4 Bahodir" });
  await expect(row).toContainText("Семейный врач");
  await expect(row.locator("td").nth(2)).not.toHaveText("gp");
  // The kit Select renders its options when it is opened.
  await page.getByRole("combobox", { name: "Роль" }).click();
  await expect(page.getByRole("option", { name: "Семейный врач" })).toHaveCount(1);
  await page.keyboard.press("Escape");
});

test.describe("system admin doctors (ADD-SPEC-010)", () => {
  const vocabulary = {
    specialties: ["cardiology", "neurology"],
    labels: {
      cardiology: { en: "Cardiologist", ru: "Кардиолог", uz: "Kardiolog", "uz-Cyrl": "Кардиолог" },
      neurology: { en: "Neurologist", ru: "Невролог", uz: "Nevrolog", "uz-Cyrl": "Невролог" },
    },
  };
  const pendingDoctor = { doctor_user_id: 41, full_name: "O4 Muxlisa Tojiboyeva-Rustamova", phone: "+998907740441", is_verified: false, created_at: "2026-09-17T10:00:00Z", active_patients: 0, specialty: "neurology", subspecialties: [] };

  test("verifies with a licence and sets a specialty from the backend vocabulary", async ({ page }) => {
    const sent: { path: string; method: string; body: unknown }[] = [];
    await page.addInitScript(() => localStorage.setItem("uzcure.lang", "ru"));
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace(/^.*\/api/, "");
      if (request.method() !== "GET") sent.push({ path, method: request.method(), body: request.postDataJSON() });
      if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role: "admin", user_id: 7 } });
      if (path === "/eb-feed/specialties") return route.fulfill({ json: vocabulary });
      if (path === "/admin/doctors/pending") return route.fulfill({ json: { total: 1, doctors: [pendingDoctor] } });
      if (path === "/admin/doctors/verified") return route.fulfill({ json: { total: 0, doctors: [] } });
      if (path === "/admin/doctors/specialty-reviews") return route.fulfill({ json: { total: 0, doctors: [] } });
      if (path === "/admin/doctors/verify") return route.fulfill({ json: { status: "approved" } });
      if (path === "/admin/doctors/41/specialty") return route.fulfill({ json: { doctor_user_id: 41, specialty: "cardiology", subspecialties: [], specialty_status: "verified", specialty_version: 3 } });
      return route.fulfill({ json: {} });
    });
    await page.goto(`${basePath}/dashboard/admin-doctors`, { waitUntil: "domcontentloaded" });
    const row = page.getByRole("row", { name: "O4 Muxlisa" });
    await expect(row).toContainText("Невролог");
    await expect(page.locator("main")).not.toContainText(/neurology|Неврология/);

    // Pending rows lead with Verify, then Set specialty.
    await row.getByRole("button").first().click();
    const dialog = page.getByRole("dialog");
    await dialog.locator('input[name="license_number"]').fill("O4-UZ-NEV-2026-0441");
    await dialog.locator('button[value="approve"]').click();
    await expect.poll(() => sent.find((s) => s.path === "/admin/doctors/verify")?.body).toEqual({ doctor_user_id: 41, approve: true, license_number: "O4-UZ-NEV-2026-0441" });

    await row.locator("button").last().click();
    const specialty = page.getByRole("dialog").locator('[data-name="specialty"]');
    // Kit options carry data-value; the shell's command palette keeps its own
    // (hidden) options in the page, which a bare [role=option] count took in.
    await specialty.click();
    await expect(page.locator('[role="option"][data-value]')).toHaveCount(3);
    await page.locator('[role="option"][data-value="cardiology"]').click();
    await page.getByRole("dialog").locator('button[type="submit"]').click();
    await expect.poll(() => sent.find((s) => s.path === "/admin/doctors/41/specialty")).toEqual({ path: "/admin/doctors/41/specialty", method: "PUT", body: { specialty: "cardiology" } });
    await expect(page.locator("[data-admin-notice]")).toContainText("Кардиолог");
    await expect(page.locator("main").getByRole("button", { name: /Review|Рассмотреть/ })).toHaveCount(0);
  });
});

test("clinic administrator: Approve in the verification dialog is sent as an approval", async ({ page }) => {
  let body: unknown = null;
  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "en"));
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^.*\/api/, "");
    if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role: "clinic_admin", user_id: 2 } });
    if (path === "/eb-feed/specialties") return route.fulfill({ json: { specialties: [], labels: {} } });
    if (path === "/clinic/doctors" && request.method() === "GET") return route.fulfill({ json: { doctors: [{ id: 9, user_id: 51, full_name: "O4 Sardor Yoʻldoshev-Mirzayev", phone: "+998907740451", specialty: null, is_verified: false, patient_count: 0, has_pending_specialty_change: false }], total: 1 } });
    if (path === "/clinic/doctors/51/verify") { body = request.postDataJSON(); return route.fulfill({ json: { status: "approved", doctor_user_id: 51, is_verified: true } }); }
    return route.fulfill({ json: {} });
  });
  await page.goto(`${basePath}/dashboard/clinic-doctors`, { waitUntil: "domcontentloaded" });
  await page.getByRole("row", { name: "O4 Sardor" }).getByRole("button", { name: "Verify" }).click();
  const dialog = page.getByRole("dialog", { name: "Verify this doctor" });
  await dialog.getByLabel("Licence", { exact: true }).fill("O4-UZ-2026-0451");
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect.poll(() => body).toEqual({ approve: true, license_number: "O4-UZ-2026-0451" });
  await expect(page.locator("[data-admin-notice]")).toHaveText("The doctor is verified and can now take patients.");
});

test.describe("governed audit trail (backend b24ff3f1)", () => {
  const governed = (id: number, event_type: string, actor_role: string, success: boolean, extra: Record<string, unknown> = {}) => ({
    id, timestamp: `2026-09-17T12:3${id}:45Z`, event_type, actor_id: actor_role === "admin" ? 7 : 2, actor_role, resource_type: "clinic", resource_id: "3", action: event_type.split(".").pop(), success, clinic_id: 3, detail_redacted: {}, ...extra,
  });

  test("is the default view, attributes each action, filters by role in the URL and shows no free text", async ({ page }) => {
    const asked: string[] = [];
    await asRole(page, "admin", "en", {
      "/admin/audit/admin-events": (url) => {
        asked.push(url.search);
        const role = url.searchParams.get("actor_role");
        const all = [governed(1, "admin.clinic.update", "admin", true, { detail_redacted: { clinic_id: "3" } }), governed(2, "admin.join_request.approve", "clinic_admin", true), governed(3, "auth.login", "clinic_admin", false)];
        const events = role ? all.filter((e) => e.actor_role === role) : all;
        return { total: events.length, page: 1, limit: 50, events };
      },
      "/admin/audit/events": () => ({ total_events: 0, warnings_on_page: 0, critical_events: 0, page: 1, limit: 50, events: [] }),
    });
    await page.goto(`${basePath}/dashboard/admin-audit`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("tab", { name: "Administrative actions and sign-ins" })).toHaveAttribute("aria-selected", "true");
    const rows = page.locator("table tbody tr");
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toContainText("admin.clinic.update");
    await expect(rows.first()).toContainText("System admin #7");
    await expect(rows.first()).toContainText("clinic #3");
    await expect(rows.first()).toContainText("clinic id: 3");
    await expect(rows.nth(2)).toContainText("Failed");
    await chooseOption(page.getByLabel("Performed by"), "clinic_admin");
    await expect(page).toHaveURL(/actor_role=clinic_admin/);
    await expect(rows).toHaveCount(2);
    expect(asked.at(-1)).toContain("actor_role=clinic_admin");
    await expect(page.locator("main")).not.toContainText(/separate audit trail that this page cannot show/);
    await expect(page.locator("main").getByRole("button", { name: /Delete|Edit/ })).toHaveCount(0);
    await page.getByRole("tab", { name: "Plan generation" }).click();
    await expect(page).toHaveURL(/trail=ai/);
    await expect(page).not.toHaveURL(/actor_role/);
  });
});

test("system admin reviews a requested specialty change from the queue", async ({ page }) => {
  const sent: unknown[] = [];
  let open = true;
  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "en"));
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^.*\/api/, "");
    if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role: "admin", user_id: 7 } });
    if (path === "/eb-feed/specialties") return route.fulfill({ json: { specialties: ["neurology", "neurosurgery"], labels: { neurology: { en: "Neurologist" }, neurosurgery: { en: "Neurosurgeon" } } } });
    if (path === "/admin/doctors/pending" || path === "/admin/doctors/verified") return route.fulfill({ json: { total: 0, doctors: [] } });
    if (path === "/admin/doctors/specialty-reviews") return route.fulfill({ json: open ? { total: 1, doctors: [{ doctor_user_id: 61, full_name: "O4 Kamola Aminova-Saidova", phone: "+998907740461", is_verified: true, created_at: "2026-09-10T08:00:00Z", active_patients: 3, specialty: "neurology", specialty_status: "verified", pending_specialty_change: { specialty: "neurosurgery", subspecialties: [], requested_at: "2026-09-16T09:00:00Z" } }] } : { total: 0, doctors: [] } });
    if (path === "/admin/doctors/61/specialty/review") { sent.push(request.postDataJSON()); open = false; return route.fulfill({ json: { doctor_user_id: 61, specialty: "neurosurgery", specialty_status: "verified", specialty_version: 3 } }); }
    return route.fulfill({ json: {} });
  });
  await page.goto(`${basePath}/dashboard/admin-doctors`, { waitUntil: "domcontentloaded" });
  const queue = page.getByRole("region", { name: "Specialty changes to review" });
  const row = queue.getByRole("row", { name: "O4 Kamola" });
  await expect(row).toContainText("Neurologist");
  await expect(row).toContainText("Neurosurgeon");
  await row.getByRole("button", { name: "Review change" }).click();
  const dialog = page.getByRole("dialog", { name: "A specialty change is waiting" });
  await dialog.getByRole("button", { name: "Refuse" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("A reason is required when refusing a specialty change.");
  expect(sent).toEqual([]);
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect.poll(() => sent).toEqual([{ approve: true }]);
  await expect(page.locator("[data-admin-notice]")).toHaveText("The specialty change was approved.");
  await expect(page.getByText("No doctor is waiting for a specialty change decision.")).toBeVisible();
});
