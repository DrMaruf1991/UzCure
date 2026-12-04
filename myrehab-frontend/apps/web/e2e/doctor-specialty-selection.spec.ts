import { expect, request as playwrightRequest, test, type APIRequestContext } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * ADD-SPEC-005 / 007 / 008 — a doctor with no recorded specialty chooses it
 * right after sign-in, before any workspace; a doctor with one never sees the
 * step; MyHub is reached already scoped.
 *
 * WRITES. Each test creates its own synthetic doctor through the clinic
 * administrator API (POST /clinic/doctors → temporary password), verifies it
 * (POST /clinic/doctors/{id}/verify), replaces the temporary password, and then
 * drives the real /login form. Needs UZCURE_FLOW_WRITES=1 and the clinic
 * administrator's credentials (UZCURE_TEST_CLINIC_ADMIN_PHONE / _PASSWORD) of
 * the isolated local tenant. Names carry "O1 SPEC".
 *
 * Proven per language and at 1366×768 and 1920×1080:
 *   - sign-in lands on /specialty (not a workspace) for specialty: null;
 *   - the list carries the API's labels in the active language and search
 *     matches the displayed label and the English label;
 *   - saving (PUT /eb-feed/profession → 200 saved) continues to the workspace,
 *     and the server now reports that specialty for the profession and the
 *     MyHub preferences;
 *   - reloading the workspace and opening MyHub never returns to the step;
 *   - a second sign-in of the same doctor goes straight to the workspace;
 *   - a deep link into MyHub for a doctor without a specialty is sent to the
 *     step with the MyHub path as its return target.
 */
const writesEnabled = process.env.UZCURE_FLOW_WRITES === "1";
const adminPhone = process.env.UZCURE_TEST_CLINIC_ADMIN_PHONE ?? "";
const adminPassword = process.env.UZCURE_TEST_CLINIC_ADMIN_PASSWORD ?? "";
const origin = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3100";

type Vocabulary = { specialties: string[]; labels: Record<string, Record<string, string>> };

async function signedIn(phone: string, password: string): Promise<APIRequestContext> {
  const context = await playwrightRequest.newContext({ baseURL: `${apiBase}/`, extraHTTPHeaders: { Origin: origin } });
  const response = await context.post("auth/login", { data: { phone, password } });
  expect(response.status(), `sign-in for ${phone}`).toBe(200);
  return context;
}

async function csrf(context: APIRequestContext): Promise<Record<string, string>> {
  const token = (await context.storageState()).cookies.find((c) => c.name === "mr_csrf")?.value;
  return token ? { "X-CSRF-Token": token } : {};
}

/** A fresh verified doctor with no specialty and a password of its own. */
async function newUnconfirmedDoctor(label: string, verify = true) {
  const suffix = `${Date.now()}`.slice(-7);
  const phone = `+99899${suffix}`;
  const admin = await signedIn(adminPhone, adminPassword);
  try {
    const created = await admin.post("clinic/doctors", { headers: await csrf(admin), data: { full_name: `O1 SPEC ${label} Doctor Abdullayev-Rakhimov ${suffix}`, phone } });
    expect(created.status(), await created.text()).toBe(201);
    const body = await created.json();
    const userId = body.doctor_user_id ?? body.user_id ?? body.doctor?.doctor_user_id;
    const temporary = body.credentials?.temporary_password ?? body.temporary_password;
    expect(userId, JSON.stringify(body)).toBeTruthy();
    expect(temporary, "a new doctor account must come with a temporary password").toBeTruthy();
    if (verify) {
    const verified = await admin.post(`clinic/doctors/${userId}/verify`, {
      headers: await csrf(admin),
      data: { approve: true, license_number: `O1-LIC-${suffix}`, license_expires_at: "2031-12-31", note: "O1 SPEC synthetic verification" },
    });
    expect(verified.status(), await verified.text()).toBe(200);
    }
    const password = `O1Spec${suffix}!x`;
    const doctor = await signedIn(phone, temporary);
    const changed = await doctor.post("auth/password/change", { headers: await csrf(doctor), data: { old_password: temporary, new_password: password } });
    expect(changed.status(), await changed.text()).toBe(200);
    await doctor.dispose();
    return { phone, password };
  } finally {
    await admin.dispose();
  }
}

test.describe("ADD-SPEC-005 specialty is chosen at sign-in", () => {
  test.skip(!writesEnabled || !adminPhone || !adminPassword, "creates synthetic doctors: needs UZCURE_FLOW_WRITES=1 and clinic administrator credentials");

  for (const viewport of [{ width: 1366, height: 768 }, { width: 1920, height: 1080 }]) {
    for (const lang of ["en", "ru", "uz", "uz-Cyrl"] as const) {
      test(`unconfirmed doctor chooses a specialty before any workspace (${lang}, ${viewport.width}×${viewport.height})`, async ({ browser }) => {
        test.setTimeout(180_000);
        const doctor = await newUnconfirmedDoctor(`${lang} ${viewport.width}`);
        const context = await browser.newContext({ viewport });
        await context.addInitScript((value) => {
          try { localStorage.setItem("uzcure.lang", value); } catch { /* storage unavailable */ }
        }, lang);
        try {
          const page = await context.newPage();
          const visited: string[] = [];
          page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) visited.push(new URL(frame.url()).pathname); });

          // Deep link first: a signed-in doctor without a specialty opening MyHub is sent to the step.
          await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
          await page.locator('input[name="phone"]').fill(doctor.phone);
          await page.locator('input[name="password"]').fill(doctor.password);
          const vocabularyResponse = page.waitForResponse((r) => r.url().endsWith("/eb-feed/specialties"));
          await page.locator('[data-sign-in-submit]').click();
          await expect(page).toHaveURL(/\/specialty\?next=%2Fdashboard%2Ftoday$/, { timeout: 30_000 });
          expect(visited.filter((path) => path.startsWith("/dashboard")), "a workspace rendered before the specialty step").toEqual([]);

          const vocabulary = (await (await vocabularyResponse).json()) as Vocabulary;
          const key = vocabulary.specialties.includes("neurology") ? "neurology" : vocabulary.specialties[0];
          const labels = vocabulary.labels[key];
          const shown = labels[lang] || (lang === "uz-Cyrl" ? labels.uz : "") || labels.en;
          const options = page.getByTestId("specialty-options");
          await expect(options.locator("[data-specialty-option]")).toHaveCount(vocabulary.specialties.length);

          // Search by the displayed label in this language, then by the English label.
          const search = page.locator("[data-specialty-search]");
          await search.fill(shown.slice(0, Math.max(4, Math.ceil(shown.length / 2))));
          await expect(options.getByRole("radio", { name: shown, exact: true })).toBeVisible();
          // The vocabulary's own search rule (useSpecialtyNames().matches): the key and
          // the English title find the specialty in every language, not only in English.
          await search.fill(key.replaceAll("_", " "));
          await expect(options.getByRole("radio", { name: shown, exact: true })).toBeVisible();
          await search.fill(labels.en);
          await expect(options.getByRole("radio", { name: shown, exact: true })).toBeVisible();
          await search.fill(`zz-no-such-specialty-${Date.now()}`);
          await expect(options.locator("[data-specialty-option]")).toHaveCount(0);
          await search.fill("");

          // No back-out (ADD-SPEC-009): browser Back stays on the step.
          await page.goBack();
          await expect(page).toHaveURL(/\/specialty/);
          await expect(page.getByTestId("specialty-save")).toBeVisible();

          // A second tab of the same session is held too.
          const secondTab = await context.newPage();
          await secondTab.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
          await expect(secondTab).toHaveURL(/\/specialty\?next=%2Fdashboard%2Ftoday$/, { timeout: 30_000 });
          await secondTab.close();

          // Deep link while still unconfirmed: MyHub is not reachable around the step.
          await page.goto(`${basePath}/dashboard/news`, { waitUntil: "domcontentloaded" });
          await expect(page).toHaveURL(/\/specialty\?next=%2Fdashboard%2Fnews$/, { timeout: 30_000 });

          // A failed save keeps the choice and says so; retrying saves it.
          await options.locator("[data-specialty-option]", { hasText: shown }).first().click();
          await expect(options.getByRole("radio", { name: shown, exact: true })).toBeChecked();
          await page.route("**/eb-feed/profession", (route) => (route.request().method() === "PUT" ? route.abort("failed") : route.continue()));
          await page.getByTestId("specialty-save").click();
          await expect(page.getByRole("alert")).toBeVisible();
          await expect(page).toHaveURL(/\/specialty/);
          await expect(options.getByRole("radio", { name: shown, exact: true })).toBeChecked();
          await page.unroute("**/eb-feed/profession");

          const saved = page.waitForResponse((r) => r.request().method() === "PUT" && r.url().endsWith("/eb-feed/profession"));
          await page.getByTestId("specialty-save").click();
          const savedResponse = await saved;
          expect(savedResponse.status()).toBe(200);
          expect((await savedResponse.json()).specialty).toBe(key);
          await expect(page).toHaveURL(/\/dashboard\/news$/, { timeout: 30_000 });

          // Server state: the profession and MyHub preferences carry the specialty.
          const profession = await page.evaluate(async (base) => (await fetch(`${base}/eb-feed/profession`, { credentials: "include" })).json(), apiBase);
          expect(profession.specialty).toBe(key);
          const preferences = await page.evaluate(async (base) => (await fetch(`${base}/eb-feed/preferences`, { credentials: "include" })).json(), apiBase);
          expect(preferences.specialty).toBe(key);

          // Reload keeps it: no return to the step, from MyHub or the workspace home.
          await page.reload({ waitUntil: "domcontentloaded" });
          await expect(page).toHaveURL(/\/dashboard\/news$/);
          await page.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 30_000 });
          await expect(page).toHaveURL(/\/dashboard\/today$/);

          // Confirmed doctor: a fresh sign-in goes straight to the workspace.
          const second = await browser.newContext({ viewport });
          try {
            const again = await second.newPage();
            const secondVisits: string[] = [];
            again.on("framenavigated", (frame) => { if (frame === again.mainFrame()) secondVisits.push(new URL(frame.url()).pathname); });
            await again.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
            await again.locator('input[name="phone"]').fill(doctor.phone);
            await again.locator('input[name="password"]').fill(doctor.password);
            await again.locator('[data-sign-in-submit]').click();
            await expect(again).toHaveURL(/\/dashboard\/today$/, { timeout: 30_000 });
            expect(secondVisits, "a doctor with a specialty was shown the step").not.toContain("/specialty");
          } finally {
            await second.close();
          }
        } finally {
          await context.close();
        }
      });
    }
  }

  test("a doctor whose specialty is saved but still pending is not held again (en)", async ({ browser }) => {
    test.setTimeout(180_000);
    const doctor = await newUnconfirmedDoctor("pending", false);
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
      await page.locator('input[name="phone"]').fill(doctor.phone);
      await page.locator('input[name="password"]').fill(doctor.password);
      await page.locator('[data-sign-in-submit]').click();
      await expect(page).toHaveURL(/\/specialty/, { timeout: 30_000 });
      await page.getByTestId("specialty-options").locator("[data-specialty-option]").first().click();
      await page.getByTestId("specialty-save").click();
      await expect(page).toHaveURL(/\/dashboard\/today$/, { timeout: 30_000 });
      const profession = await page.evaluate(async (base) => (await fetch(`${base}/eb-feed/profession`, { credentials: "include" })).json(), apiBase);
      expect(profession.specialty).toBeTruthy();
      expect(profession.status, "an unapproved doctor's specialty is recorded, not confirmed").not.toBe("verified");
      await page.goto(`${basePath}/dashboard/news`, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(3_000);
      await expect(page).toHaveURL(/\/dashboard\/news$/);
    } finally {
      await context.close();
    }
  });

  test("a server 428 SPECIALTY_REQUIRED routes to the step even when the session read says otherwise (en)", async ({ browser }) => {
    test.setTimeout(180_000);
    const doctor = await newUnconfirmedDoctor("428");
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
      await page.evaluate(async ([base, phone, password]) => {
        await fetch(`${base}/auth/login`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ phone, password }) });
      }, [apiBase, doctor.phone, doctor.password] as const);
      // A stale answer, once: the gate's first profession read claims a specialty, so only
      // the API's own 428 on the page's data requests can send the doctor to the step.
      await page.route("**/eb-feed/profession", async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        await route.fulfill({ response, json: { ...body, specialty: "neurology", status: "verified" } });
      }, { times: 1 });
      let refused = 0;
      page.on("response", (r) => { if (r.status() === 428) refused += 1; });
      await page.goto(`${basePath}/dashboard/patients`, { waitUntil: "domcontentloaded" });
      await expect(page).toHaveURL(/\/specialty\?next=%2Fdashboard%2Fpatients$/, { timeout: 30_000 });
      expect(refused, "the server did not hold the session").toBeGreaterThan(0);
    } finally {
      await context.close();
    }
  });
});
