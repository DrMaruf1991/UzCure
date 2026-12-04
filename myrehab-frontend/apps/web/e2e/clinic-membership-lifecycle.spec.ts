/* FLOW-009 on the local stack: clinic administrator ↔ doctor membership, end to end,
 * with real writes and no page.route.
 *
 * What it proves, each step against the server's answer rather than the screen's
 * optimism:
 *   1. a doctor the clinic creates is only INVITED, and accepts in shared Settings
 *      (before this change no screen could accept, so the chain stopped here);
 *   2. the clinic removes the doctor, and the doctor's already-open Settings shows
 *      the lost access after a reload, with /auth/me agreeing;
 *   3. the doctor asks to join again from Settings, and the administrator approves
 *      on Join requests (before this change the page could only list requests);
 *   4. a request decided elsewhere between click and confirm is reported as stale,
 *      not as a success, and the list shows the server's state;
 *   5. a doctor opening the administrator's page is refused.
 *
 * Every account it creates is synthetic, prefixed "O4", with a random phone, on
 * the loopback stack only. */
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";
import { chooseOption, optionCount } from "./support/kit-select";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const loopback = (url: string) => ["127.0.0.1", "localhost", "[::1]"].includes(new URL(url).hostname);
if (!loopback(apiBase) || (process.env.PLAYWRIGHT_BASE_URL && !loopback(process.env.PLAYWRIGHT_BASE_URL))) {
  throw new Error(`clinic-membership-lifecycle writes memberships and runs against a loopback stack only; API ${apiBase}`);
}

const CLINIC_ADMIN = {
  phone: process.env.UZCURE_TEST_CLINIC_ADMIN_PHONE ?? "+998901234501",
  password: process.env.UZCURE_TEST_CLINIC_ADMIN_PASSWORD ?? "",
};

let stackIsLive = false;
test.beforeAll(async ({ request }) => {
  stackIsLive = await request.get(`${new URL(apiBase).origin}/health/live`, { timeout: 5_000 }).then((r) => r.ok(), () => false);
});

/** Password sign-in from the app's origin, storing what sign-in-form.tsx stores. */
async function signIn(browser: Browser, phone: string, password: string): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage();
  await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
  const status = await page.evaluate(async ({ apiBase, phone, password }) => {
    const response = await fetch(`${apiBase}/auth/login`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ phone, password }),
    });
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

/** An authenticated API call from inside the page, with the stored CSRF token. */
async function call(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(async ({ apiBase, method, path, body }) => {
    const csrf = sessionStorage.getItem("uzcure.csrfToken") ?? "";
    const response = await fetch(`${apiBase}${path}`, {
      method,
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrf },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    let json: unknown = null;
    try { json = JSON.parse(text); } catch { json = text; }
    return { status: response.status, json };
  }, { apiBase, method, path, body });
}

test("clinic membership: invite → accept in Settings → remove → re-request → approve", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  test.setTimeout(180_000);

  const suffix = String(Date.now()).slice(-7);
  const doctorPhone = `+99890${suffix}`;
  const doctorName = `O4 Shahnoza Abdurahmonova-Qodirova ${suffix}`;

  /* 1. The clinic administrator adds the doctor through the Doctors page. */
  const admin = await signIn(browser, CLINIC_ADMIN.phone, CLINIC_ADMIN.password);
  await admin.page.goto(`${basePath}/dashboard/clinic-doctors`, { waitUntil: "domcontentloaded" });
  await admin.page.getByRole("button", { name: "Add a doctor" }).click();
  const addDialog = admin.page.getByRole("dialog", { name: "Add a doctor to this clinic" });
  await addDialog.getByLabel("Full name").fill(doctorName);
  await addDialog.getByLabel("Phone").fill(doctorPhone);
  /* Since backend ecdcd984 a doctor with no specialty is held (428) until one is
     chosen at sign-in (OPUS-1's step); the clinic records a declared one, which
     stays "pending" until the system administrator's conditions hold. */
  await expect.poll(() => optionCount(addDialog.getByLabel("Specialty (optional)"))).toBeGreaterThan(1);
  await chooseOption(addDialog.getByLabel("Specialty (optional)"), "neurology");
  await addDialog.getByRole("button", { name: "Create doctor" }).click();
  const credentials = admin.page.getByRole("dialog", { name: "Sign-in details for this doctor" });
  await expect(credentials).toBeVisible();
  const temporaryPassword = (await credentials.locator("[data-credential='password']").textContent())?.trim() ?? "";
  expect(temporaryPassword.length, "the one-time password is shown").toBeGreaterThan(8);

  /* The account starts as an invitation, which is why the roster does not list it. */
  const invitedRows = await call(admin.page, "GET", "/clinic/join-requests?status_filter=invited&initiated_by=admin");
  const invitation = (invitedRows.json as { requests: { id: number; doctor_name: string }[] }).requests.find((row) => row.doctor_name === doctorName);
  expect(invitation, "the created doctor is an admin-initiated invitation").toBeTruthy();

  /* The Join requests page now shows it, with the withdraw control. */
  await admin.page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: "domcontentloaded" });
  const invitedRegion = admin.page.getByRole("region", { name: "Invitations waiting for the doctor" });
  await expect(invitedRegion.getByRole("row", { name: doctorName }).getByRole("button", { name: "Withdraw invitation" })).toBeVisible();

  /* 2. The doctor signs in, sets a password, and accepts in shared Settings. */
  const doctorFirst = await signIn(browser, doctorPhone, temporaryPassword);
  const newPassword = `O4-${suffix}-Doc!`;
  expect((await call(doctorFirst.page, "POST", "/auth/password/change", { old_password: temporaryPassword, new_password: newPassword })).status).toBe(200);
  await doctorFirst.context.close();
  const doctor = await signIn(browser, doctorPhone, newPassword);
  /* Memberships live on the Settings "Clinic" tab (#clinic deep link). */
  await doctor.page.goto(`${basePath}/dashboard/settings#clinic`, { waitUntil: "domcontentloaded" });
  const memberships = doctor.page.getByRole("article", { name: "Clinic memberships", exact: true });
  await expect(memberships.getByRole("heading", { name: "Member of 0" })).toBeVisible();
  await memberships.getByRole("button", { name: "Accept invitation" }).click();
  await doctor.page.getByRole("dialog", { name: "Join this clinic?" }).getByRole("button", { name: "Accept invitation" }).click();
  await expect(memberships.getByRole("status")).toContainText("You joined");
  await expect(memberships.getByRole("heading", { name: "Member of 1" })).toBeVisible();
  expect(((await call(doctor.page, "GET", "/auth/me")).json as { has_clinic_access: boolean }).has_clinic_access).toBe(true);

  /* 3. The administrator removes the doctor from the Doctors page. */
  await admin.page.goto(`${basePath}/dashboard/clinic-doctors`, { waitUntil: "domcontentloaded" });
  const doctorRow = admin.page.getByRole("row", { name: doctorName });
  /* Removal is in the row's menu since the 2026-09-25 rebuild. */
  await doctorRow.getByRole("button", { name: /^More actions/ }).click();
  await admin.page.getByRole("menuitem", { name: "Remove from clinic" }).click();
  const removeDialog = admin.page.getByRole("dialog", { name: "Remove this doctor from the clinic?" });
  await removeDialog.getByRole("button", { name: "Remove from clinic" }).click();
  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("The doctor was removed from this clinic. Patient assignments closed: 0.");
  await expect(admin.page.getByRole("row", { name: doctorName })).toHaveCount(0);

  /* The doctor's session was open the whole time. The server answers with the new
     authorization at once; the open Settings page shows it on reload. */
  expect(((await call(doctor.page, "GET", "/auth/me")).json as { has_clinic_access: boolean }).has_clinic_access).toBe(false);
  await doctor.page.reload({ waitUntil: "domcontentloaded" });
  await expect(doctor.page.getByText("No active access")).toBeVisible();
  await expect(memberships.getByRole("heading", { name: "Member of 0" })).toBeVisible();

  /* 4. The doctor asks to join again, from Settings. */
  await chooseOption(memberships.getByLabel("Ask to join a clinic"), { label: "Default Clinic" });
  await memberships.getByRole("button", { name: "Send request" }).click();
  await expect(memberships.getByRole("status")).toHaveText("Your request was sent. The clinic administrator decides on it.");
  await expect(memberships.getByRole("group", { name: "Requests waiting for a clinic" })).toContainText("Default Clinic");

  /* 5. The administrator approves it on Join requests. */
  await admin.page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: "domcontentloaded" });
  const awaiting = admin.page.getByRole("region", { name: "Awaiting your decision" });
  const requestRow = awaiting.getByRole("row", { name: doctorName });
  await requestRow.getByRole("button", { name: "Approve" }).click();
  await admin.page.getByRole("dialog", { name: "Approve this join request?" }).getByRole("button", { name: "Approve" }).click();
  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("The request was approved. The doctor is now a member of this clinic.");
  await expect(awaiting.getByRole("row", { name: doctorName })).toHaveCount(0);
  await expect(admin.page.getByRole("region", { name: "Decided" }).getByRole("row", { name: doctorName })).toContainText("Active");

  expect(((await call(doctor.page, "GET", "/auth/me")).json as { has_clinic_access: boolean }).has_clinic_access).toBe(true);
  await doctor.page.reload({ waitUntil: "domcontentloaded" });
  await expect(memberships.getByRole("heading", { name: "Member of 1" })).toBeVisible();

  /* The member is now verified from the Doctors page. "Approve" must be read
     as approval: the form used to drop the pressed button and refuse instead. */
  await admin.page.goto(`${basePath}/dashboard/clinic-doctors`, { waitUntil: "domcontentloaded" });
  await admin.page.getByRole("row", { name: doctorName }).getByRole("button", { name: "Verify" }).click();
  const verifyDialog = admin.page.getByRole("dialog", { name: "Verify this doctor" });
  await verifyDialog.getByLabel("Licence", { exact: true }).fill(`O4-UZ-${suffix}`);
  await verifyDialog.getByRole("button", { name: "Approve" }).click();
  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("The doctor is verified and can now take patients.");
  expect(((await call(doctor.page, "GET", "/auth/me")).json as { is_doctor_verified: boolean }).is_doctor_verified).toBe(true);

  /* A doctor on the administrator's page is refused, and no request data renders. */
  await doctor.page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: "domcontentloaded" });
  await expect(doctor.page.getByText("This workspace is not available for your role.")).toBeVisible();
  await expect(doctor.page.locator("main")).not.toContainText(doctorName);

  expect(await admin.page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await doctor.context.close();
  await admin.context.close();
});

test("a join request decided elsewhere is reported as stale, not approved", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  test.setTimeout(120_000);

  const suffix = String(Date.now()).slice(-7);
  const doctorPhone = `+99891${suffix}`;
  const doctorName = `O4 Javlonbek Ergashev-Toshpoʻlatov ${suffix}`;
  const admin = await signIn(browser, CLINIC_ADMIN.phone, CLINIC_ADMIN.password);

  /* Set-up through the API (the flow above proves the screens that do this). */
  const created = await call(admin.page, "POST", "/clinic/doctors", { full_name: doctorName, phone: doctorPhone, specialty: "cardiology" });
  expect(created.status).toBe(201);
  const temporaryPassword = (created.json as { temporary_password: string }).temporary_password;
  const doctorUserId = (created.json as { user_id: number }).user_id;
  const doctorFirst = await signIn(browser, doctorPhone, temporaryPassword);
  const newPassword = `O4-${suffix}-Doc!`;
  expect((await call(doctorFirst.page, "POST", "/auth/password/change", { old_password: temporaryPassword, new_password: newPassword })).status).toBe(200);
  await doctorFirst.context.close();
  const doctor = await signIn(browser, doctorPhone, newPassword);
  const invites = await call(doctor.page, "GET", "/doctors/join-requests?scope=incoming");
  expect(invites.status, JSON.stringify(invites.json)).toBe(200);
  const invite = (invites.json as { requests: { id: number }[] }).requests[0];
  expect((await call(doctor.page, "POST", `/doctors/invitations/${invite.id}/reject`)).status).toBe(200);
  const requested = await call(doctor.page, "POST", "/doctors/join-requests", { clinic_id: 1 });
  expect(requested.status).toBe(201);
  const requestId = (requested.json as { id: number }).id;

  await admin.page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: "domcontentloaded" });
  const row = admin.page.getByRole("region", { name: "Awaiting your decision" }).getByRole("row", { name: doctorName });
  await row.getByRole("button", { name: "Decline" }).click();
  const dialog = admin.page.getByRole("dialog", { name: "Decline this join request?" });
  await expect(dialog).toBeVisible();

  /* Between the click and the confirmation another administrator approves it. */
  expect((await call(admin.page, "POST", `/clinic/join-requests/${requestId}/approve`, {})).status).toBe(200);
  await dialog.getByRole("button", { name: "Decline" }).click();

  await expect(admin.page.locator("[data-admin-notice]")).toHaveText("This request was already decided or withdrawn. The list now shows its current state.");
  await expect(admin.page.getByRole("region", { name: "Decided" }).getByRole("row", { name: doctorName })).toContainText("Active");
  const membership = await call(admin.page, "GET", `/clinic/doctors/${doctorUserId}`);
  expect((membership.json as { membership_status: string }).membership_status).toBe("active");

  await doctor.context.close();
  await admin.context.close();
});
