import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const locales = [
  { code: "en", overview: "Overview", workflow: "Shifts & visits", assigned: "Assigned patients", empty: "No assigned patients", ready: "Patronage nurse dashboard", hubReady: "Where to go first", today: "Today", schedule: "Today's home visit schedule", noVisits: "No visits today", alerts: "Alerts", documentation: "Documentation" },
  { code: "uz", overview: "Umumiy", workflow: "Smenalar va tashriflar", assigned: "Biriktirilgan bemorlar", empty: "Biriktirilgan bemorlar yoʻq", ready: "Patronaj hamshira boshqaruv paneli", hubReady: "Avval qayerga borish", today: "Bugun", schedule: "Bugungi uyga tashrif jadvali", noVisits: "Bugun tashriflar yoʻq", alerts: "Ogohlantirishlar", documentation: "Hujjatlashtirish" },
  { code: "ru", overview: "Обзор", workflow: "Смены и визиты", assigned: "Назначенные пациенты", empty: "Нет назначенных пациентов", ready: "Панель патронажной медсестры", hubReady: "С чего начать", today: "Сегодня", schedule: "График визитов на дом на сегодня", noVisits: "Сегодня визитов нет", alerts: "Оповещения", documentation: "Документация" },
  { code: "uz-Cyrl", overview: "Умумий", workflow: "Сменалар ва ташрифлар", assigned: "Бириктирилган беморлар", empty: "Бириктирилган беморлар йўқ", ready: "Патронаж ҳамшира бошқарув панели", hubReady: "Аввал қаерга бориш", today: "Бугун", schedule: "Бугунги уйга ташриф жадвали", noVisits: "Бугун ташрифлар йўқ", alerts: "Огоҳлантиришлар", documentation: "Ҳужжатлаштириш" },
] as const;

for (const locale of locales) {
  test(`nurse overview reflects the live assignment state in ${locale.code}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, locale.code);
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/dashboard/nurse`, { waitUntil: "domcontentloaded" });
      // Evaluated after navigation: a fetch on about:blank has no origin.
      const liveState = await page.evaluate(async (endpoint) => {
        const response = await fetch(`${endpoint}/nurse/patients`, {
          credentials: "include",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(`nurse patients failed: ${response.status}`);
        const payload = await response.json() as unknown;
        const now = new Date();
        const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
        const visitsResponse = await fetch(`${endpoint}/nurse-visits/?date_filter=${encodeURIComponent(local)}`, {
          credentials: "include",
          headers: { Accept: "application/json" },
        });
        if (!visitsResponse.ok) throw new Error(`nurse visits failed: ${visitsResponse.status}`);
        const visits = await visitsResponse.json() as unknown;
        return {
          assignedPatients: Array.isArray(payload) ? payload.length : 0,
          todayVisits: Array.isArray(visits) ? visits.length : 0,
        };
      }, apiBase);

      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.overview })).toBeVisible();
      await expect(page.locator("main").getByText(locale.workflow, { exact: true }).first()).toBeVisible();
      await expect(page.locator("main").getByText(locale.assigned, { exact: true }).first()).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: liveState.assignedPatients ? locale.hubReady : locale.empty })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/Patient care queue|Nursing queue|No patients are assigned yet|Your patient list is ready/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

      await page.goto(`${basePath}/dashboard/nurse-today`, { waitUntil: "domcontentloaded" });
      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.today })).toBeVisible();
      await expect(page.getByText(locale.schedule, { exact: true }).first()).toBeVisible();
      if (!liveState.todayVisits) await expect(page.getByRole("heading", { level: 2, name: locale.noVisits })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/Today's protected queue|Today's queue|No nurse visits are scheduled for today|Review all home visits/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

      await page.goto(`${basePath}/dashboard/nurse-home-visits`, { waitUntil: "domcontentloaded" });
      // One list card now: the day is a row group of it, titled by an h3.
      await expect(page.locator("main").getByRole("heading", { level: 3, name: locale.schedule })).toBeVisible();
      await page.goto(`${basePath}/dashboard/nurse-patients`, { waitUntil: "domcontentloaded" });
      await expect(page.locator("main").getByRole("heading", { level: 2, name: locale.ready })).toBeVisible();
      await page.goto(`${basePath}/dashboard/nurse-alerts`, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1, name: locale.alerts })).toBeVisible();
      await page.goto(`${basePath}/dashboard/nurse-documentation`, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1, name: locale.documentation })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/Read-only preview|migration preview|No completed visit documentation yet|No clinical alerts are currently assigned/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    } finally {
      await context.close();
    }
  });
}
