import { expect, test, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";
import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * Patient Settings → "Your care team" must never print a backend "no specialty"
 * sentinel as if it were the doctor's specialty.
 *
 * THE DEFECT. `GET /patients/me/doctors` serializes `Doctor.specialty` raw
 * (backend app/api/endpoints/patients.py, `specialty=doctor_profile.specialty`),
 * and the column defaults to the literal "unspecified" (app/models/doctor.py:23).
 * components/uz/patient-profile.tsx printed `{doctor.specialty}` verbatim, so a
 * patient read "Test Doctor · Verified · unspecified" — reproduced identically on
 * staging data and on the local synthetic tenant, in all four languages. The
 * backend's own classifier (app/services/doctor_specialty.py:29) treats "",
 * "general", "unspecified" and "unknown" as no specialty; lib/specialties.ts
 * knew only "unspecified"/"none"/…, so "general" and "unknown" would still have
 * printed on every screen that uses the shared helper.
 *
 * Two layers:
 *   1. unstubbed — the real care-team response of the signed-in synthetic
 *      patient; whatever specialty values it carries, none that means "no
 *      specialty" may appear on the page.
 *   2. boundary fixture — one doctor per sentinel plus one canonical key, in all
 *      four languages: sentinels vanish, the canonical key is translated.
 */

const SENTINELS = ["unspecified", "Unspecified", "general", "unknown", ""];

/* ADD-SPEC-008: the expected title is the vocabulary's own practitioner title,
   read from GET /eb-feed/specialties, never a copy kept in this test. */
let REHABILITATION: Record<string, string> = {};
test.beforeAll(async ({ request }) => {
  const response = await request.get(`${apiBase}/eb-feed/specialties`);
  expect(response.status()).toBe(200);
  const vocabulary = (await response.json()) as { labels: Record<string, Record<string, string>> };
  REHABILITATION = vocabulary.labels.rehabilitation;
  expect(REHABILITATION?.en, "vocabulary names rehabilitation").toBeTruthy();
});

async function careTeamArticles(page: Page) {
  await page.goto(`${basePath}/dashboard/patient-settings`, { waitUntil: "domcontentloaded" });
  const articles = page.locator("main [data-care-team-doctor]");
  await expect(articles.first()).toBeVisible({ timeout: 20_000 });
  return articles;
}

test.describe("patient care team never shows a no-specialty sentinel", () => {
  test("unstubbed: the real care-team response renders without its sentinel specialty", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      const doctorsResponse = page.waitForResponse((r) => r.url().includes("/patients/me/doctors"));
      const articles = await careTeamArticles(page);
      const payload = (await (await doctorsResponse).json()) as { doctors?: Array<{ full_name?: string; specialty?: string | null }> };
      const doctors = payload.doctors ?? [];
      expect(doctors.length, "the synthetic patient must have an assigned doctor for this check to mean anything").toBeGreaterThan(0);
      const text = (await articles.allInnerTexts()).join("\n");
      for (const doctor of doctors) {
        const value = (doctor.specialty ?? "").trim();
        if (value && SENTINELS.includes(value.toLowerCase())) {
          expect(text, `care team printed the sentinel specialty "${value}"`).not.toMatch(new RegExp(`\\b${value}\\b`, "i"));
        }
      }
    } finally {
      await context.close();
    }
  });

  for (const lang of ["en", "ru", "uz", "uz-Cyrl"] as const) {
    test(`boundary fixture (${lang}): sentinels vanish, a canonical specialty is translated`, async ({ browser }) => {
      const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
      try {
        const page = await context.newPage();
        const doctors = [
          ...SENTINELS.map((specialty, index) => ({
            doctor_user_id: 9100 + index,
            full_name: `O1 Sentinel Doctor ${index} Abdurakhmonov-Kholmatova`,
            specialty,
            assignment_role: "consultant",
            assigned_at: "2026-09-17T09:00:00Z",
            is_verified: true,
          })),
          { doctor_user_id: 9200, full_name: "O1 Canonical Doctor Toshmatova", specialty: "rehabilitation", assignment_role: "primary", assigned_at: "2026-09-17T09:00:00Z", is_verified: true },
        ];
        await page.route("**/patients/me/doctors", (route) =>
          route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ patient_id: 1, doctors }) }),
        );
        const articles = await careTeamArticles(page);
        await expect(articles).toHaveCount(doctors.length);
        for (let index = 0; index < SENTINELS.length; index += 1) {
          const article = articles.filter({ hasText: `O1 Sentinel Doctor ${index} ` });
          await expect(article).toHaveCount(1);
          const body = await article.innerText();
          expect(body, `sentinel "${SENTINELS[index]}" rendered as a specialty in ${lang}`).not.toMatch(/\b(unspecified|general|unknown)\b/i);
        }
        await expect(articles.filter({ hasText: "O1 Canonical Doctor Toshmatova" })).toContainText(REHABILITATION[lang]);
        await expect(articles.filter({ hasText: "O1 Canonical Doctor Toshmatova" })).not.toContainText("rehabilitation");
      } finally {
        await context.close();
      }
    });
  }
});
