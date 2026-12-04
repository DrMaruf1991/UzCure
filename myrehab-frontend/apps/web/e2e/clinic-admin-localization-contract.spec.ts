import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const locales = [
  { code: "en", navAria: "Workspace navigation", overview: "Overview", workspace: "Clinic management", dashboard: "Dashboard", requests: "Join requests", title: "Clinic overview", dashboardDescription: "Your clinic's patients, doctors, and pending requests. Scoped to your clinic only.", patients: "Patients", doctors: "Doctors", reports: "Clinic reports", reportsNav: "Reports" },
  { code: "uz", navAria: "Ish maydoni navigatsiyasi", overview: "Umumiy", workspace: "Klinika boshqaruvi", dashboard: "Boshqaruv paneli", requests: "Qoʻshilish soʻrovlari", title: "Klinika sharhi", dashboardDescription: "Klinikangiz bemorlari, shifokorlari va soʻrovlari. Faqat oʻz klinikangiz doirasida.", patients: "Bemorlar", doctors: "Shifokorlar", reports: "Klinika hisobotlari", reportsNav: "Hisobotlar" },
  { code: "ru", navAria: "Навигация по рабочему пространству", overview: "Обзор", workspace: "Управление клиникой", dashboard: "Панель", requests: "Заявки на вступление", title: "Обзор клиники", dashboardDescription: "Пациенты, врачи и заявки вашей клиники. Только в пределах вашей клиники.", patients: "Пациенты", doctors: "Врачи", reports: "Отчёты клиники", reportsNav: "Отчеты" },
  { code: "uz-Cyrl", navAria: "Иш майдони навигацияси", overview: "Умумий", workspace: "Клиника бошқаруви", dashboard: "Бошқарув панели", requests: "Қўшилиш сўровлари", title: "Клиника шарҳи", dashboardDescription: "Клиникангиз беморлари, шифокорлари ва сўровлари. Фақат ўз клиникангиз доирасида.", patients: "Беморлар", doctors: "Шифокорлар", reports: "Клиника ҳисоботлари", reportsNav: "Ҳисоботлар" },
] as const;

for (const locale of locales) {
  test(`clinical admin overview reflects the authorized clinic state in ${locale.code}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "clinic_admin", apiBase, basePath, locale.code);
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/dashboard/clinic`, { waitUntil: "domcontentloaded" });
      // Evaluated after navigation: a fetch on about:blank has no origin.
      const hasRecords = await page.evaluate(async (endpoint) => {
        const response = await fetch(`${endpoint}/clinic/stats`, { credentials: "include", headers: { Accept: "application/json" } });
        if (!response.ok) throw new Error(`clinic stats failed: ${response.status}`);
        const payload = await response.json() as { total_patients?: number; total_doctors?: number };
        return Boolean(payload.total_patients || payload.total_doctors);
      }, apiBase);

      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.overview })).toBeVisible();
      await expect(page.locator("body")).toContainText(locale.workspace);
      await expect(page.getByRole("navigation", { name: locale.navAria }).getByRole("link", { name: locale.requests })).toBeVisible();
      if (hasRecords) {
        await expect(page.getByRole("heading", { level: 2, name: locale.title })).toBeVisible();
        await expect(page.getByRole("region", { name: locale.patients })).toBeVisible();
        await expect(page.getByRole("region", { name: locale.doctors })).toBeVisible();
      }
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/Clinic administration|Clinic operations|Clinic workspace is connected|Read-only operational data|Diagnosis not recorded|Unassigned|No active plan/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

      const routes = [
        // The workspace shell owns the single route heading. The ready gate
        // deliberately does not repeat the older "Clinic overview" h2, so the
        // dashboard contract asserts its localized operational description.
        { path: "clinic-dashboard", heading: locale.dashboard, content: locale.dashboardDescription },
        { path: "clinic-patients", heading: locale.patients, content: locale.patients },
        { path: "clinic-doctors", heading: locale.doctors, content: locale.doctors },
        { path: "clinic-requests", heading: locale.requests, content: locale.requests },
        { path: "clinic-reports", heading: locale.reportsNav, content: locale.reports },
      ];
      for (const route of routes) {
        await page.goto(`${basePath}/dashboard/${route.path}`, { waitUntil: "domcontentloaded" });
        await expect(page.getByRole("heading", { level: 1, name: route.heading })).toBeVisible();
        await expect(page.locator("main")).toContainText(route.content);
        if (locale.code !== "en") {
          await expect(page.locator("main")).not.toContainText(/Your clinic's patients|Patient operations|Doctor operations|Membership requests|Clinic analytics|Loading clinic|is connected|Mutation controls remain withheld|live service responded|clinic-scoped backend/);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
      }
    } finally {
      await context.close();
    }
  });
}
