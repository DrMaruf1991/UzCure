/**
 * ADD-SPEC-008 / ADD-SPEC-001: every screen names a doctor's specialty with the
 * practitioner title served by GET /api/eb-feed/specialties, in the reader's
 * language, and only from there.
 *
 * The oracle is the live vocabulary itself (read by this test from the local
 * API), never a copy of labels. The vocabulary response is DELAYED in the
 * browser, so a screen that renders names without subscribing to the shared
 * store (lib/specialties.ts) shows nothing and fails here — the defect class
 * found when the patient care team (uz/patient-profile.tsx) printed no
 * specialty at all after the table was retired.
 *
 * Patient care team: the doctor is a boundary fixture (one canonical key).
 * Clinic and system administrator doctor tables: unstubbed — every row with a
 * recorded vocabulary key must show that key's title from the live vocabulary.
 * Sessions are real (Explore door; system admin by synthetic password login).
 */
import { expect, test, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;
type Titles = Record<(typeof LOCALES)[number], string>;

let titles: Titles;
let allTitles: Record<string, Titles>;
test.beforeAll(async ({ request }) => {
  const response = await request.get(`${apiBase}/eb-feed/specialties`);
  expect(response.status()).toBe(200);
  const vocabulary = (await response.json()) as { specialties: string[]; labels: Record<string, Titles> };
  expect(vocabulary.specialties).toContain("neurology");
  allTitles = vocabulary.labels;
  titles = vocabulary.labels.neurology;
  for (const lang of LOCALES) expect(titles[lang], `vocabulary names neurology in ${lang}`).toBeTruthy();
});

async function openWorkspace(page: Page, role: string, lang: string) {
  await page.goto("/login");
  await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
  const status = await page.evaluate(
    async ([base, workspaceRole]) =>
      (await fetch(`${base}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: workspaceRole }) })).status,
    [apiBase, role] as const,
  );
  expect(status).toBe(200);
}

async function delayVocabulary(page: Page, ms = 1500) {
  await page.route("**/api/eb-feed/specialties", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, ms));
    await route.continue();
  });
}

for (const lang of LOCALES) {
  test(`patient care team names the doctor's specialty from the vocabulary (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openWorkspace(page, "patient", lang);
    await delayVocabulary(page);
    await page.route("**/api/patients/me/doctors", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ patient_id: 1, doctors: [{ doctor_user_id: 9300, full_name: "O5 Specialty Fixture Doctor", specialty: "neurology", assignment_role: "primary", assigned_at: "2026-09-17T09:00:00Z", is_verified: true }] }),
      }),
    );
    await page.goto("/dashboard/patient-settings");
    const card = page.locator("main").getByRole("article").filter({ hasText: "O5 Specialty Fixture Doctor" });
    await expect(card).toBeVisible({ timeout: 20_000 });
    await expect(card).toContainText(titles[lang], { timeout: 15_000 });
    await expect(card).not.toContainText("neurology");
  });
}

type Row = { full_name?: string | null; specialty?: string | null };

async function expectTableNamesFromVocabulary(page: Page, lang: (typeof LOCALES)[number], rows: Row[]) {
  const named = rows.filter((row) => row.full_name && row.specialty && allTitles[row.specialty]);
  expect(named.length, "at least one doctor row with a vocabulary key, or this check proves nothing").toBeGreaterThan(0);
  for (const row of named) {
    const tr = page.locator("main").getByRole("row", { name: row.full_name as string }).first();
    await expect(tr).toBeVisible({ timeout: 20_000 });
    await expect(tr, `${row.full_name} (${row.specialty}) in ${lang}`).toContainText(allTitles[row.specialty as string][lang], { timeout: 15_000 });
  }
}

for (const lang of LOCALES) {
  test(`clinic administrator doctor table names specialties from the vocabulary (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openWorkspace(page, "clinic_admin", lang);
    await delayVocabulary(page);
    const list = page.waitForResponse((r) => new URL(r.url()).pathname.endsWith("/api/clinic/doctors") && r.request().method() === "GET");
    await page.goto("/dashboard/clinic-doctors");
    const payload = (await (await list).json()) as { doctors?: Row[] } | Row[];
    await expectTableNamesFromVocabulary(page, lang, Array.isArray(payload) ? payload : (payload.doctors ?? []));
  });
}

test("system administrator doctor tables name specialties from the vocabulary (ru, uz-Cyrl)", async ({ page }) => {
  const phone = process.env.UZCURE_TEST_SYSTEM_ADMIN_PHONE;
  const password = process.env.UZCURE_TEST_SYSTEM_ADMIN_PASSWORD;
  test.skip(!phone || !password, "UZCURE_TEST_SYSTEM_ADMIN_PHONE / _PASSWORD not set (synthetic local account)");
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/login");
  const status = await page.evaluate(
    async ([base, p, pw]) => (await fetch(`${base}/auth/login`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ phone: p, password: pw }) })).status,
    [apiBase, phone as string, password as string] as const,
  );
  expect(status).toBe(200);
  for (const lang of ["ru", "uz-Cyrl"] as const) {
    await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
    await page.unroute("**/api/eb-feed/specialties");
    await delayVocabulary(page);
    const verified = page.waitForResponse((r) => r.url().includes("/api/admin/doctors/verified"));
    await page.goto("/dashboard/admin-doctors");
    const payload = (await (await verified).json()) as { doctors?: Row[]; items?: Row[] } | Row[];
    const rows = Array.isArray(payload) ? payload : (payload.doctors ?? payload.items ?? []);
    await expectTableNamesFromVocabulary(page, lang, rows);
  }
});
