import { expect, test } from "@playwright/test";

import { uzcureCopy } from "../src/lib/uzcure-copy";

// The sign-in title is the rebuilt page's own copy (42e957da), in each language.
const locales = [
  { code: "en", loginTitle: `${uzcureCopy.en.login.documentTitle} | UzCure`, dashboardTitle: "Users | UzCure" },
  { code: "uz", loginTitle: `${uzcureCopy.uz.login.documentTitle} | UzCure`, dashboardTitle: "Foydalanuvchilar | UzCure" },
  { code: "ru", loginTitle: `${uzcureCopy.ru.login.documentTitle} | UzCure`, dashboardTitle: "Пользователи | UzCure" },
  { code: "uz-Cyrl", loginTitle: `${uzcureCopy["uz-Cyrl"].login.documentTitle} | UzCure`, dashboardTitle: "Фойдаланувчилар | UzCure" },
] as const;

for (const locale of locales) {
  test(`${locale.code} title survives hard reload and a protected deep link`, async ({ page }) => {
    await page.addInitScript((code) => localStorage.setItem("uzcure.lang", code), locale.code);
    await page.goto("/login");
    await expect(page).toHaveTitle(locale.loginTitle);
    await page.reload();
    await expect(page).toHaveTitle(locale.loginTitle);

    await page.goto("/dashboard/admin-users-mgmt");
    await expect(page).toHaveTitle(locale.dashboardTitle);
    await page.reload();
    await expect(page).toHaveTitle(locale.dashboardTitle);
  });
}
