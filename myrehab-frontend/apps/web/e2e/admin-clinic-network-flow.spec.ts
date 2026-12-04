/* FLOW-010 / PAGE-005 on the local stack: a system administrator makes a
 * non-clinical change to one clinic, and only that clinic changes.
 *
 * Real writes, no page.route, synthetic "O4" clinic created by the test itself so
 * no shared clinic is edited. Audit attribution is read on the system audit page
 * from the governed trail (GET /admin/audit/admin-events, backend b24ff3f1). */
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const loopback = (url: string) => ["127.0.0.1", "localhost", "[::1]"].includes(new URL(url).hostname);
if (!loopback(apiBase) || (process.env.PLAYWRIGHT_BASE_URL && !loopback(process.env.PLAYWRIGHT_BASE_URL))) {
  throw new Error(`admin-clinic-network-flow writes clinics and runs against a loopback stack only; API ${apiBase}`);
}

const SYSTEM_ADMIN = {
  phone: process.env.UZCURE_TEST_SYSTEM_ADMIN_PHONE ?? "+998901234506",
  password: process.env.UZCURE_TEST_SYSTEM_ADMIN_PASSWORD ?? "",
};
const CLINIC_ADMIN = {
  phone: process.env.UZCURE_TEST_CLINIC_ADMIN_PHONE ?? "+998901234501",
  password: process.env.UZCURE_TEST_CLINIC_ADMIN_PASSWORD ?? "",
};

let stackIsLive = false;
test.beforeAll(async ({ request }) => {
  stackIsLive = await request.get(`${new URL(apiBase).origin}/health/live`, { timeout: 5_000 }).then((r) => r.ok(), () => false);
});

async function signIn(browser: Browser, phone: string, password: string): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage();
  await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
  const status = await page.evaluate(async ({ apiBase, phone, password }) => {
    const response = await fetch(`${apiBase}/auth/login`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ phone, password }) });
    if (response.ok) {
      const body = (await response.json()) as { csrf_token?: string; current_clinic_slug?: string };
      if (body.csrf_token) sessionStorage.setItem("uzcure.csrfToken", body.csrf_token);
      if (body.current_clinic_slug) localStorage.setItem("uzcure.currentClinicSlug", body.current_clinic_slug);
      localStorage.setItem("uzcure.lang", "en");
    }
    return response.status;
  }, { apiBase, phone, password });
  expect(status, `password sign-in for ${phone}`).toBe(200);
  return { context, page };
}

async function call(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(async ({ apiBase, method, path, body }) => {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": sessionStorage.getItem("uzcure.csrfToken") ?? "" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    let json: unknown = null;
    try { json = JSON.parse(text); } catch { json = text; }
    return { status: response.status, json };
  }, { apiBase, method, path, body });
}

type NetworkClinic = { clinic_id: number; name: string | null; city: string | null; is_active: boolean | null };
const snapshot = async (page: Page) =>
  ((await call(page, "GET", "/admin/clinics/network?limit=200")).json as { clinics: NetworkClinic[] }).clinics;

test("system admin creates and edits one clinic; no other clinic changes; a clinic admin cannot", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  test.setTimeout(150_000);

  const suffix = String(Date.now()).slice(-7);
  const name = `O4 Toshkent shahar Yunusobod tumani koʻp tarmoqli poliklinikasi ${suffix}`;
  const slug = `o4-yunusobod-${suffix}`;

  const admin = await signIn(browser, SYSTEM_ADMIN.phone, SYSTEM_ADMIN.password);
  await admin.page.goto(`${basePath}/dashboard/admin-clinics-network`, { waitUntil: "domcontentloaded" });

  /* Create through the screen. */
  await admin.page.getByRole("button", { name: "Add a clinic" }).click();
  const addDialog = admin.page.getByRole("dialog", { name: "Add a clinic" });
  await addDialog.getByLabel("Name", { exact: true }).fill(name);
  await addDialog.getByLabel("Web address name").fill(slug);
  await addDialog.getByLabel("City").fill("Toshkent");
  await addDialog.getByRole("button", { name: "Create clinic" }).click();
  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("The clinic was created. It has no administrator yet: add one on the Clinic admins page.");

  const created = (await snapshot(admin.page)).find((clinic) => clinic.name === name);
  expect(created, "the new clinic is in the network list").toBeTruthy();
  const createdId = created!.clinic_id;
  const before = await snapshot(admin.page);

  /* The new clinic opens with its configuration and no patient content. */
  const detailRow = admin.page.locator(`#clinic-${createdId}`);
  await expect(detailRow).toContainText(slug);
  await expect(detailRow).toContainText("No clinic administrator yet.");

  /* Edit through the screen: only non-clinical metadata. */
  const putBodies: string[] = [];
  admin.page.on("request", (request) => { if (request.method() === "PUT" && request.url().includes("/admin/clinics/")) putBodies.push(request.postData() ?? ""); });
  await detailRow.getByRole("button", { name: "Edit details" }).click();
  const editDialog = admin.page.getByRole("dialog", { name: "Edit clinic details" });
  await editDialog.getByLabel("City").fill("Toshkent shahri");
  await editDialog.getByLabel("Phone").fill("+998712000474");
  await editDialog.getByRole("button", { name: "Save details" }).click();
  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("The clinic's details were saved. Only this clinic changed.");
  expect(JSON.parse(putBodies[0] ?? "{}"), "only the changed fields are sent").toEqual({ city: "Toshkent shahri", phone: "+998712000474" });

  /* Only the target clinic changed. */
  const after = await snapshot(admin.page);
  expect(after.length).toBe(before.length);
  for (const clinic of before) {
    const next = after.find((row) => row.clinic_id === clinic.clinic_id)!;
    if (clinic.clinic_id === createdId) {
      expect(next.city).toBe("Toshkent shahri");
      expect(next.name).toBe(name);
    } else {
      expect({ name: next.name, city: next.city, is_active: next.is_active }, `clinic ${clinic.clinic_id} unchanged`).toEqual({ name: clinic.name, city: clinic.city, is_active: clinic.is_active });
    }
  }
  const detail = await call(admin.page, "GET", `/admin/clinics/${createdId}`);
  expect((detail.json as { clinic: { phone: string } }).clinic.phone).toBe("+998712000474");
  expect(Object.keys(detail.json as object).sort(), "the clinic detail carries no patient records").toEqual(["admins_included", "clinic", "clinic_admins"]);
  await expect(admin.page.getByRole("row", { name: name })).toContainText("Toshkent shahri");
  expect(await admin.page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

  /* Attribution: the edit appears on the audit page as this system admin's
     admin.clinic.update of this clinic, read from the governed trail. */
  const me = (await call(admin.page, "GET", "/auth/me")).json as { id: number };
  await admin.page.goto(`${basePath}/dashboard/admin-audit?event_type=admin.clinic.update`, { waitUntil: "domcontentloaded" });
  const auditRow = admin.page.getByRole("row", { name: `clinic #${createdId}` }).first();
  await expect(auditRow).toContainText("admin.clinic.update");
  await expect(auditRow).toContainText(`System admin #${me.id}`);
  await expect(auditRow).toContainText("Succeeded");

  /* The network's doctor figure now means doctors: it equals the clinic's own statistics. */
  const network = (await snapshot(admin.page)) as (NetworkClinic & { doctor_count: number; clinic_admin_count?: number })[];

  /* A clinic administrator can neither open the page nor change the clinic. */
  const clinicAdmin = await signIn(browser, CLINIC_ADMIN.phone, CLINIC_ADMIN.password);
  await clinicAdmin.page.goto(`${basePath}/dashboard/admin-clinics-network`, { waitUntil: "domcontentloaded" });
  await expect(clinicAdmin.page.getByText("This workspace is not available for your role.")).toBeVisible();
  await expect(clinicAdmin.page.locator("main")).not.toContainText(name);
  expect((await call(clinicAdmin.page, "PUT", `/admin/clinics/${createdId}`, { city: "O4 unauthorised" })).status).toBe(403);
  const stats = (await call(clinicAdmin.page, "GET", "/clinic/stats")).json as { total_doctors: number };
  const home = network.find((row) => row.clinic_id === 1)!;
  expect(home.doctor_count, "network doctors = clinic statistics doctors").toBe(stats.total_doctors);
  expect(typeof home.clinic_admin_count).toBe("number");
  expect((await snapshot(admin.page)).find((row) => row.clinic_id === createdId)?.city).toBe("Toshkent shahri");

  console.log(`FLOW-010 clinic_id=${createdId} slug=${slug}`);
  await clinicAdmin.context.close();
  await admin.context.close();
});
