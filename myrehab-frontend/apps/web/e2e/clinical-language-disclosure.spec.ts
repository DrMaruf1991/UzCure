import { expect, test, type Page } from "@playwright/test";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");

async function signInPatient(page: Page) {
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
}

const clinicalPlan = {
  status: "active",
  plan: {
    plan_id: 91,
    condition_name: "8 hafta oldingi ishemik insult",
    diagnosis: "8 hafta oldingi ishemik insult",
    status: "active",
    patient_summary: "Mashqlarni sekin bajaring va har kuni bir xil vaqtda takrorlang",
  },
};

for (const locale of [
  {
    code: "en",
    output: "uz",
    title: "This clinical plan is in Uzbek (Latin script).",
    interfaceText: "Your interface is in English.",
  },
  {
    code: "uz",
    output: "ru",
    title: "Bu klinik reja rus tilida yozilgan.",
    interfaceText: "Interfeysingiz oʻzbek tilida (lotin yozuvi).",
  },
  {
    code: "ru",
    output: "uz-cyrl",
    title: "Язык этого клинического плана — узбекский (кириллица).",
    interfaceText: "Язык интерфейса — русский.",
  },
  {
    code: "uz-Cyrl",
    output: "english",
    title: "Бу клиник режа инглиз тилида ёзилган.",
    interfaceText: "Интерфейсингиз ўзбек тилида (кирилл ёзуви).",
  },
] as const) {
  test(`patient sees the approved clinical-language mismatch in ${locale.code}`, async ({ page }) => {
    await page.addInitScript(language => localStorage.setItem("myrehab_lang", language), locale.code);
    await page.route("**/api/plans/my/current", route =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...clinicalPlan,
          plan: { ...clinicalPlan.plan, output_language: locale.output },
        }),
      }),
    );

    await signInPatient(page);
    await page.goto("/dashboard/patient-plan", { waitUntil: "domcontentloaded" });

    const disclosure = page.getByTestId("clinical-language-mismatch");
    await expect(disclosure).toBeVisible();
    await expect(disclosure).toContainText(locale.title);
    await expect(disclosure).toContainText(locale.interfaceText);
    await expect(disclosure).toContainText(/approved|tasdiqlagan|утверждённом|тасдиқлаган/i);
    // The doctor-approved Uzbek text remains byte-for-byte visible. The
    // browser must disclose its language, never silently translate it.
    await expect(page.getByText(clinicalPlan.plan.patient_summary)).toBeVisible();
  });
}

test("matching plan and interface languages stay quiet", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz-Cyrl"));
  await page.route("**/api/plans/my/current", route =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ...clinicalPlan,
        plan: { ...clinicalPlan.plan, output_language: "uzbek_cyrillic" },
      }),
    }),
  );

  await signInPatient(page);
  await page.goto("/dashboard/patient-plan", { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("clinical-language-mismatch")).toHaveCount(0);
});

test("Today discloses the language of the approved plan", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "en"));
  await page.route("**/api/dashboard/today", route =>
    route.fulfill({ status: 200, json: { has_plan: true, tasks: [], progress: { total: 0, completed: 0 } } }),
  );
  await page.route("**/api/patients/me", route => route.fulfill({ status: 200, json: {} }));
  await page.route("**/api/plans/my/current", route =>
    route.fulfill({
      status: 200,
      json: {
        plan: {
          output_language: "uz",
        },
      },
    }),
  );
  await page.route("**/api/patient-medications/my", route =>
    route.fulfill({ status: 200, json: { medications: [] } }),
  );

  await signInPatient(page);
  await page.goto("/dashboard/patient-today", { waitUntil: "domcontentloaded" });

  await expect(page.getByTestId("clinical-language-mismatch")).toContainText(
    "This clinical plan is in Uzbek (Latin script).",
  );
});
