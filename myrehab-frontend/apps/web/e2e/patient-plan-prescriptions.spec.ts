import { expect, test, type Page } from "@playwright/test";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");

async function openPatientPlan(page: Page) {
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.evaluate(async endpoint => {
    const response = await fetch(`${endpoint}/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ role: "patient" }),
    });
    if (!response.ok) throw new Error(`workspace access failed: ${response.status}`);
  }, apiBase);
  await page.goto("/dashboard/patient-plan", { waitUntil: "domcontentloaded" });
}

const approvedPlan = {
  status: "active",
  plan: {
    plan_id: 41,
    condition_name: "Approved condition",
    status: "active",
    current_phase_number: 1,
    total_phases: 2,
    diet_recommendations: {
      tailored_for: ["Approved indication"],
      recommended_foods: [{ category: "Approved food category", examples: "Approved example", purpose: "Approved purpose" }],
      foods_to_avoid: [{ category: "Approved limited food", reason: "Approved reason" }],
      supplements: [{ name: "Approved supplement", reason: "Approved supplement reason", frequency: "Approved schedule", duration: "Approved duration" }],
      additional_recommendations: ["Approved additional guidance"],
    },
  },
};

for (const locale of [
  { code: "en", monitoring: "Your prescribed monitoring", nutrition: "Approved nutrition and supplements", pending: "Range awaiting clinician confirmation" },
  { code: "uz", monitoring: "Sizga buyurilgan kuzatuv", nutrition: "Tasdiqlangan ovqatlanish va qoʻshimchalar", pending: "Oraliq klinitsist tasdigʻini kutmoqda" },
  { code: "ru", monitoring: "Назначенный вам мониторинг", nutrition: "Утверждённое питание и добавки", pending: "Диапазон ожидает подтверждения клинициста" },
  { code: "uz-Cyrl", monitoring: "Сизга буюрилган кузатув", nutrition: "Тасдиқланган овқатланиш ва қўшимчалар", pending: "Оралиқ клиницист тасдиғини кутмоқда" },
] as const) {
  /* The plan prescribes no home monitoring (removed 2026-10-01): its card and
     its range wording are gone in every language; the indicated nutrition stays. */
  test(`indicated nutrition renders and no monitoring card is drawn in ${locale.code}`, async ({ page }) => {
    await page.addInitScript(language => localStorage.setItem("myrehab_lang", language), locale.code);
    await page.route("**/api/plans/my/current", route => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(approvedPlan) }));

    await openPatientPlan(page);

    await expect(page.getByRole("heading", { name: locale.monitoring })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: locale.nutrition })).toBeVisible();
    await expect(page.getByText(locale.pending)).toHaveCount(0);
    await expect(page.getByText("Approved supplement", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}

test("empty approved plan does not invent monitoring, diet, or supplements", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "en"));
  await page.route("**/api/plans/my/current", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({ status: "active", plan: { plan_id: 42, condition_name: "Approved condition", diet_recommendations: {} } }),
  }));

  await openPatientPlan(page);

  await expect(page.getByRole("heading", { name: "Your prescribed monitoring" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Approved nutrition and supplements" })).toHaveCount(0);
  await expect(page.getByText("Approved supplement", { exact: true })).toHaveCount(0);
});
