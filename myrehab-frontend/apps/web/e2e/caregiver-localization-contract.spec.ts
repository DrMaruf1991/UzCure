import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const locales = [
  { code: "en", navAria: "Workspace navigation", overview: "Overview", eyebrow: "Care coordination", today: "Today's care", plan: "Patient plan", empty: "No linked patients yet", ready: "People in your care" },
  { code: "uz", navAria: "Ish maydoni navigatsiyasi", overview: "Umumiy", eyebrow: "Parvarishni muvofiqlashtirish", today: "Bugungi parvarish", plan: "Bemor rejasi", empty: "Hali bogʻlangan bemorlar yoʻq", ready: "Parvarishingizdagi insonlar" },
  { code: "ru", navAria: "Навигация по рабочему пространству", overview: "Обзор", eyebrow: "Координация ухода", today: "Сегодняшний уход", plan: "План пациента", empty: "Пока нет связанных пациентов", ready: "Люди под вашей опекой" },
  { code: "uz-Cyrl", navAria: "Иш майдони навигацияси", overview: "Умумий", eyebrow: "Парваришни мувофиқлаштириш", today: "Бугунги парвариш", plan: "Бемор режаси", empty: "Ҳали боғланган беморлар йўқ", ready: "Парваришингиздаги инсонлар" },
] as const;

// The four locale tests differ only in a client-side language preference; the
// caregiver session behind them is identical. Signing in once and replaying the
// cookies keeps the assertions unchanged while removing three of every four
// calls to the IP-rate-limited /auth/workspace-access.
for (const locale of locales) {
  test(`caregiver overview reflects the live link state in ${locale.code}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "caregiver", apiBase, basePath, locale.code);
    try {
      const page = await context.newPage();
      // Navigate first: a fetch evaluated on about:blank has no origin, so the
      // cross-origin request to the API fails before it is sent.
      await page.goto(`${basePath}/dashboard/caregiver`, { waitUntil: "domcontentloaded" });
      const linkedPatients = await page.evaluate(async (endpoint) => {
        const response = await fetch(`${endpoint}/caregivers/dashboard`, {
          credentials: "include",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(`caregiver dashboard failed: ${response.status}`);
        const payload = (await response.json()) as { patients?: unknown[] };
        return Array.isArray(payload.patients) ? payload.patients.length : 0;
      }, apiBase);

      await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
      await expect(page.getByRole("heading", { level: 1, name: locale.overview })).toBeVisible();
      await expect(page.getByText(locale.eyebrow, { exact: true }).first()).toBeVisible();
      const navigation = page.getByRole("navigation", { name: locale.navAria });
      await expect(navigation.getByRole("link", { name: locale.today })).toBeVisible();
      await expect(navigation.getByRole("link", { name: locale.plan })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: linkedPatients ? locale.ready : locale.empty })).toBeVisible();
      if (locale.code !== "en") {
        await expect(page.locator("main")).not.toContainText(/People in your care|Care coordination|Today's care|Patient plan/);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    } finally {
      await context.close();
    }
  });
}
