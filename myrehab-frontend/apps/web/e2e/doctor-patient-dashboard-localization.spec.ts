import { expect, test, type Page } from "@playwright/test";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");

async function openWorkspace(page: Page, role: "doctor" | "patient", route: string) {
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.evaluate(async ({ endpoint, requestedRole }) => {
    const response = await fetch(`${endpoint}/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ role: requestedRole }),
    });
    if (!response.ok) throw new Error(`workspace access failed: ${response.status}`);
  }, { endpoint: apiBase, requestedRole: role });
  await page.goto(route, { waitUntil: "domcontentloaded" });
  await page.getByRole("heading", { level: 1 }).waitFor();
  await settled(page);
}

/**
 * Wait for the workspace to report that it has finished loading.
 *
 * The H1 above is rendered by the page SHELL, so it appears while the clinical
 * body is still fetching. Every asserted heading on these pages lives behind an
 * async gate instead -- components/uz/patient-today.tsx:984 returns
 * <LoadingState/> until `settled`. Waiting only for the H1 therefore races the
 * data, and CI run 32332871146 lost that race:
 *
 *     line 37  H1 "Bugungi tiklanish rejasi"                  PASSED
 *     line 38  heading "Bugun oʻzingizni qanday his qilyapsiz?" not found
 *
 * Reproduced against https://uzcure.com by delaying only `/dashboard/today`,
 * the one request that decides whether the body renders (the others on this page
 * are `.catch(() => null)`):
 *
 *     no delay, wait for H1 only   -> pass
 *     9s delay, wait for H1 only   -> FAIL, busy=1, headings=['H1:Bugungi tiklanish rejasi']
 *     9s delay, wait for settled   -> pass
 *
 * LoadingState renders `aria-busy="true"`, so the page states its own condition
 * and the test asserts on that rather than on elapsed time. This does not mask
 * real failures: an error state is not busy, so the wait returns immediately and
 * the content assertion still fails, as it should.
 */
async function settled(page: Page) {
  await page.waitForFunction(
    () => !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]'),
    undefined,
    { timeout: 30_000 },
  );
}

test.describe("Doctor and Patient production-language contract", () => {
  test.use({ locale: "uz-UZ" });

  test("Uzbek doctor dashboard contains clinical language, not test implementation copy", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await openWorkspace(page, "doctor", "/dashboard/today");
    await expect(page.locator("html")).toHaveAttribute("lang", "uz");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Klinik boshqaruv markazi");
    await expect(page.getByRole("heading", { name: "Klinik signallar" })).toBeVisible();
    await expect(page.locator("main")).not.toContainText(/no fake|evidence boundary|clinical service|backend/i);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });

  test("Uzbek patient dashboard is fully localized and keeps seven-role clinical data connected", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await openWorkspace(page, "patient", "/dashboard/patient-today");
    await expect(page.locator("html")).toHaveAttribute("lang", "uz");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bugungi tiklanish rejasi");
    await expect(page.getByRole("heading", { name: "Bugun oʻzingizni qanday his qilyapsiz?" })).toBeVisible();
    const activePlan = await page.evaluate(async endpoint => {
      const response = await fetch(`${endpoint}/plans/my/current`, {
        credentials: "include",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(`active plan failed: ${response.status}`);
      return await response.json() as { plan?: Record<string, unknown> | null };
    }, apiBase);
    // The plan carries no stop criteria, emergency action or home monitoring
    // (removed 2026-10-01), and the page draws none of them.
    for (const retired of ["emergency_stop_criteria", "emergency_action", "monitoring_parameters"])
      expect(Object.keys(activePlan.plan ?? {}), retired).not.toContain(retired);
    await expect(page.getByRole("heading", { name: "Qachon toʻxtash va yordam olish kerak" })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Hozir yordam kerakmi?" })).toBeVisible();
    await expect(page.locator("main")).not.toContainText(/javob bering|mashqlar bloklanadi/i);
    // The vitals entry offers the readings the vitals API accepts, not a
    // prescription: eight numeric fields, no range beside them. Its heading is
    // ptVitalsTitle, "Hayotiy maʼlumotlarni yozib oling" in the uz corpus.
    const vitalsPanel = page.locator("[data-vitals-log]");
    await expect(vitalsPanel.getByRole("heading", { name: "Hayotiy maʼlumotlarni yozib oling" })).toBeVisible();
    await expect(vitalsPanel.locator('input[type="number"]')).toHaveCount(8);
    // Generic fallback checks must still not be invented.
    await expect(page.getByText("Chest pain or pressure?")).toHaveCount(0);
    await expect(page.getByText("Aspirin 81 mg")).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Ish maydoni navigatsiyasi" })).not.toContainText("My disease");
    await expect(page.locator("main")).not.toContainText(/today's|care team|not recorded|training|clinical service|backend|\bfuture\b|\bdue\b|\bmissed\b|\btaken\b/i);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
});

for (const locale of [
  { code: "uz", documentLanguage: "uz", helpTitle: "Hozir yordam kerakmi?", statuses: { taken: "Qabul qilindi", skipped: "Oʻtkazib yuborildi", missed: "Qabul qilinmadi", due: "Hozir vaqti", future: "Kutilmoqda" } },
  { code: "uz-Cyrl", documentLanguage: "uz-Cyrl", helpTitle: "Ҳозир ёрдам керакми?", statuses: { taken: "Қабул қилинди", skipped: "Ўтказиб юборилди", missed: "Қабул қилинмади", due: "Ҳозир вақти", future: "Кутилмоқда" } },
  { code: "ru", documentLanguage: "ru", helpTitle: "Нужна помощь сейчас?", statuses: { taken: "Принято", skipped: "Пропущено", missed: "Не принято", due: "Пора принять", future: "Предстоит" } },
  { code: "en", documentLanguage: "en", helpTitle: "Need help now?", statuses: { taken: "Taken", skipped: "Skipped", missed: "Missed", due: "Due now", future: "Upcoming" } },
] as const) {
  test(`patient medication timing stays synchronized in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem("myrehab_lang", language), locale.code);
    await openWorkspace(page, "patient", "/dashboard/patient-today");

    await expect(page.locator("html")).toHaveAttribute("lang", locale.documentLanguage);
    await expect(page.getByRole("heading", { name: locale.helpTitle })).toBeVisible();
    await expect(page.locator("main")).not.toContainText(/If any YES|exercises are blocked|javob bering|mashqlar bloklanadi|Отвечайте|упражнения заблокированы|жавоб беринг|машқлар блокланади/i);
    await expect(page.getByText("Aspirin 81 mg")).toBeVisible();
    const liveSlots = await page.evaluate(async (endpoint) => {
      const response = await fetch(`${endpoint}/patient-medications/my`, { credentials: "include", headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`medication schedule failed: ${response.status}`);
      const payload = await response.json() as { medications?: Array<{ slots_today?: Array<{ slot: string; status: keyof typeof locale.statuses }> }> };
      return payload.medications?.flatMap((medication) => medication.slots_today ?? []) ?? [];
    }, apiBase);
    expect(liveSlots.length).toBeGreaterThan(0);
    for (const slot of liveSlots) {
      const translatedStatus = locale.statuses[slot.status] ?? ({ uz: "Kutilmoqda", "uz-Cyrl": "Кутилмоқда", ru: "Предстоит", en: "Upcoming" } as const)[locale.code];
      await expect(page.getByText(`${slot.slot} · ${translatedStatus}`)).toBeVisible();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}
