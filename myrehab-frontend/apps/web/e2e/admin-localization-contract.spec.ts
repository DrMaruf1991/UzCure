import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const locales = [
  { code: "en", overview: "Overview", workspace: "System administration", role: "System admin", dashboard: "Dashboard", ready: "System overview", users: "Users", usersTitle: "User management", doctors: "Doctors", clinicsNav: "Clinics", clinics: "Clinic admins", analytics: "Analytics", analyticsTitle: "Platform analytics", audit: "Audit log", auditTitle: "Audit log", empty: "No data available" },
  { code: "uz", overview: "Umumiy", workspace: "Tizim boshqaruvi", role: "Tizim administratori", dashboard: "Boshqaruv paneli", ready: "Tizimning umumiy koʻrinishi", users: "Foydalanuvchilar", usersTitle: "Foydalanuvchi boshqaruvi", doctors: "Shifokorlar", clinicsNav: "Klinikalar", clinics: "Klinika adminlari", analytics: "Analitika", analyticsTitle: "Platforma tahlili", audit: "Audit jurnali", auditTitle: "Audit jurnali", empty: "Maʼlumot yoʻq" },
  { code: "ru", overview: "Обзор", workspace: "Управление системой", role: "Системный администратор", dashboard: "Панель", ready: "Обзор системы", users: "Пользователи", usersTitle: "Управление пользователями", doctors: "Врачи", clinicsNav: "Клиники", clinics: "Админы клиник", analytics: "Аналитика", analyticsTitle: "Аналитика платформы", audit: "Журнал", auditTitle: "Журнал аудита", empty: "Нет данных" },
  { code: "uz-Cyrl", overview: "Умумий", workspace: "Тизим бошқаруви", role: "Тизим администратори", dashboard: "Бошқарув панели", ready: "Тизимнинг умумий кўриниши", users: "Фойдаланувчилар", usersTitle: "Фойдаланувчи бошқаруви", doctors: "Шифокорлар", clinicsNav: "Клиникалар", clinics: "Клиника админлари", analytics: "Аналитика", analyticsTitle: "Платформа таҳлили", audit: "Аудит журнали", auditTitle: "Аудит журнали", empty: "Маʼлумот йўқ" },
] as const;

// The demo door never mints the `admin` role (it bypasses row-level security);
// this contract needs a credentialed administrator session.
test.skip(!process.env.UZCURE_TEST_SYSTEM_ADMIN_PHONE, "admin sessions require credentials; the workspace door refuses the role");

for (const locale of locales) {
  test(`system admin overview reflects the authorized live state in ${locale.code}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "system_admin", apiBase, basePath, locale.code);
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}/dashboard/admin`, { waitUntil: "domcontentloaded" });
      // Evaluated after navigation: a fetch on about:blank has no origin.
      const hasDashboard = await page.evaluate(async (endpoint) => {
        const response = await fetch(`${endpoint}/admin/dashboard`, { credentials: "include", headers: { Accept: "application/json" } });
        if (!response.ok) throw new Error(`admin dashboard failed: ${response.status}`);
        const payload = await response.json() as unknown;
        return Boolean(payload && typeof payload === "object" && Object.keys(payload).length);
      }, apiBase);

      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.overview })).toBeVisible();
      await expect(page.locator("main").getByText(locale.role, { exact: true }).first()).toBeVisible();
      await expect(page.locator("body")).toContainText(locale.workspace);
      await expect(page.locator("body")).toContainText(locale.clinics);
      await expect(page.locator("body")).toContainText(locale.audit);
      await expect(page.getByRole("heading", { level: 2, name: hasDashboard ? locale.ready : locale.empty })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/System operations|Operations workspace|Administrative controls are ready/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

      const routes = [
        { path: "admin-dashboard", heading: locale.dashboard, content: locale.ready },
        { path: "admin-users-mgmt", heading: locale.users, content: locale.usersTitle },
        { path: "admin-doctors", heading: locale.doctors, content: locale.doctors },
        { path: "admin-clinics-network", heading: locale.clinicsNav, content: locale.clinicsNav },
        { path: "admin-clinic-admins", heading: locale.clinics, content: locale.clinics },
        { path: "admin-analytics", heading: locale.analytics, content: locale.analyticsTitle },
        { path: "admin-audit", heading: locale.audit, content: locale.auditTitle },
      ];
      for (const route of routes) {
        await page.goto(`${basePath}/dashboard/${route.path}`, { waitUntil: "domcontentloaded" });
        await expect(page.getByRole("heading", { level: 1, name: route.heading })).toBeVisible();
        await expect(page.locator("main")).toContainText(route.content);
        if (locale.code !== "en") {
          await expect(page.locator("main")).not.toContainText(/System operations|Account governance|Clinical credentialing|Network operations|Clinic admin governance|Operational analytics|Safety audit|Loading system|is connected|Mutation controls remain withheld|protected admin|protected platform|protected analytics/);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
      }
    } finally {
      await context.close();
    }
  });
}
