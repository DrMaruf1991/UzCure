import { expect, test, type Page } from "@playwright/test";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
const locales = [
  { code: "en", title: "Sign in to continue.", action: "Sign in securely", caregiver: "Assisted exercises — select patient", nurse: "Patronage nurse dashboard", clinic: "Clinic overview", admin: "System overview" },
  { code: "uz", title: "Davom etish uchun tizimga kiring.", action: "Xavfsiz kirish", caregiver: "Yordamchi mashqlar — bemorni tanlang", nurse: "Patronaj hamshira boshqaruv paneli", clinic: "Klinika sharhi", admin: "Tizimning umumiy koʻrinishi" },
  { code: "uz-Cyrl", title: "Давом этиш учун тизимга киринг.", action: "Хавфсиз кириш", caregiver: "Ёрдамчи машқлар — беморни танланг", nurse: "Патронаж ҳамшира бошқарув панели", clinic: "Клиника шарҳи", admin: "Тизимнинг умумий кўриниши" },
  { code: "ru", title: "Войдите, чтобы продолжить.", action: "Безопасный вход", caregiver: "Вспомогательные упражнения — выберите пациента", nurse: "Панель патронажной медсестры", clinic: "Обзор клиники", admin: "Обзор системы" },
] as const;

async function selectLocale(page: Page, code: string, route: string) {
  await page.evaluate(language => localStorage.setItem("myrehab_lang", language), code);
  await page.goto(route, { waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("lang", code);
}

async function openWorkspace(page: Page, role: "caregiver" | "nurse" | "clinic_admin" | "system_admin") {
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  const status = await page.evaluate(async ({ endpoint, requestedRole }) => {
    const response = await fetch(`${endpoint}/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ role: requestedRole }),
    });
    return response.status;
  }, { endpoint: apiBase, requestedRole: role });
  expect(status).toBe(200);
}

test("signed-out workspace boundary is fully localized in all four languages", async ({ page }) => {
  await page.goto("/dashboard/patient-plan", { waitUntil: "domcontentloaded" });
  for (const locale of locales) {
    await selectLocale(page, locale.code, "/dashboard/patient-plan");
    await expect(page.getByRole("heading", { name: locale.title })).toBeVisible();
    await expect(page.getByRole("link", { name: locale.action })).toBeVisible();
    if (locale.code !== "en") {
      await expect(page.getByText("Sign in to continue.", { exact: true })).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Sign in securely" })).toHaveCount(0);
    }
  }
});

test("caregiver care circle uses governed copy in all four languages", async ({ page }) => {
  await openWorkspace(page, "caregiver");
  for (const locale of locales) {
    await selectLocale(page, locale.code, "/dashboard/caregiver-today");
    await expect(page.getByText(locale.caregiver, { exact: true })).toBeVisible();
    if (locale.code !== "en") await expect(page.getByText("Assisted exercises — select patient", { exact: true })).toHaveCount(0);
  }
});

test("nurse patient roster uses governed copy in all four languages", async ({ page }) => {
  await openWorkspace(page, "nurse");
  for (const locale of locales) {
    await selectLocale(page, locale.code, "/dashboard/nurse-patients");
    await expect(page.getByRole("heading", { name: locale.nurse })).toBeVisible();
    if (locale.code !== "en") await expect(page.getByRole("heading", { name: "Patronage nurse dashboard" })).toHaveCount(0);
  }
});

test("clinic administrator overview uses governed copy in all four languages", async ({ page }) => {
  await openWorkspace(page, "clinic_admin");
  for (const locale of locales) {
    await selectLocale(page, locale.code, "/dashboard/clinic");
    await expect(page.getByRole("heading", { name: locale.clinic })).toBeVisible();
    if (locale.code !== "en") await expect(page.getByRole("heading", { name: "Clinic overview" })).toHaveCount(0);
  }
});

// The system-administrator half of this contract needs a credentialed session:
// the door never issues `admin` (it bypasses row-level security). The refusal
// half still runs, because that is what a clinic administrator meets today.
test("system administrator overview rejects clinic administrators", async ({ page }) => {
  await openWorkspace(page, "clinic_admin");
  await selectLocale(page, "en", "/dashboard/admin");
  await expect(page.getByRole("heading", { name: "This workspace is not available for your role." })).toBeVisible();
  await expect(page.getByRole("heading", { name: "System overview" })).toHaveCount(0);
});
