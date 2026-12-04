import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const locales = [
  { code: "en", today: "Today", workspace: "Family practice", population: "Territorial patients", alerts: "Alerts", caseload: "Authorised territorial caseload", empty: "No active territorial assignments" },
  { code: "uz", today: "Bugun", workspace: "Oilaviy shifokor amaliyoti", population: "Hududiy bemorlar", alerts: "Ogohlantirishlar", caseload: "Ruxsat etilgan hududiy bemorlar roʻyxati", empty: "Faol hududiy biriktiruvlar yoʻq" },
  { code: "ru", today: "Сегодня", workspace: "Семейная практика", population: "Территориальные пациенты", alerts: "Оповещения", caseload: "Разрешённый территориальный список пациентов", empty: "Нет активных территориальных прикреплений" },
  { code: "uz-Cyrl", today: "Бугун", workspace: "Оилавий шифокор амалиёти", population: "Ҳудудий беморлар", alerts: "Огоҳлантиришлар", caseload: "Рухсат этилган ҳудудий беморлар рўйхати", empty: "Фаол ҳудудий бириктирувлар йўқ" },
] as const;

for (const locale of locales) {
  test(`GP today is localized and reflects the live territorial state in ${locale.code}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "gp", apiBase, basePath, locale.code);
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/dashboard/gp-today`, { waitUntil: "domcontentloaded" });
      // Evaluated after navigation: a fetch on about:blank has no origin.
      const assignmentCount = await page.evaluate(async (endpoint) => {
        const response = await fetch(`${endpoint}/territory/today`, { credentials: "include", headers: { Accept: "application/json" } });
        if (!response.ok) throw new Error(`territory today failed: ${response.status}`);
        const payload = await response.json() as { items?: unknown[] };
        return Array.isArray(payload.items) ? payload.items.length : 0;
      }, apiBase);

      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.today })).toBeVisible();
      await expect(page.locator("main").getByText(locale.workspace, { exact: true })).toBeVisible();
      await expect(page.locator("body")).toContainText(locale.population);
      // The territorial destinations that exist and are served. Six further GP
      // screens once sat here — referrals, care team, population health,
      // medications, rehabilitation, reports — and every one declared an
      // /api/territory/* contract that 404s in production, so they could only
      // render "unavailable". They were withdrawn; this asserts what remains.
      await expect(page.locator("body")).toContainText(locale.alerts);

      // And the withdrawn destinations must STAY withdrawn. Without this the
      // removal is unprotected: a nav entry pointing at a contract that does
      // not exist could be re-added and nothing would notice until a GP
      // clicked it and reached a screen that can never load.
      for (const gone of ["gp-medications", "gp-rehabilitation", "gp-referrals",
                          "gp-messages", "gp-population-health", "gp-reports"]) {
        await expect(
          page.getByRole("navigation").locator(`a[href*="${gone}"]`),
          `${gone} has no backing contract and must not be offered`,
        ).toHaveCount(0);
      }
      // The page's purpose is the caseload card's description line; the card's title
      // and, for an empty day, the empty state are the headings.
      await expect(page.getByRole("heading", { level: 2, name: assignmentCount ? locale.caseload : locale.empty })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/Family practice|What this page shows|Authorised territorial caseload/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    } finally {
      await context.close();
    }
  });
}
