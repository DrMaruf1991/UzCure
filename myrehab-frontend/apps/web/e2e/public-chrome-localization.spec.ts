import { expect, test } from "@playwright/test";

const locales = [
  { label: "English", language: "en", trigger: "Language: English", theme: "Dark mode" },
  { label: "O'zbekcha", language: "uz", trigger: "Til: O'zbekcha", theme: "Qorongʻi rejim" },
  { label: "Русский", language: "ru", trigger: "Язык: Русский", theme: "Тёмная тема" },
  { label: "Ўзбекча", language: "uz-Cyrl", trigger: "Тил: Ўзбекча", theme: "Қоронғи режим" },
] as const;

test("landing brand target exists and public controls follow all four locales", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#readiness")).toHaveCount(1);
  await expect(page.getByRole("link", { name: /UzCure clinical platform overview/i })).toHaveAttribute("href", "#readiness");

  for (const locale of locales) {
    const languageButton = page.locator('button[aria-haspopup="menu"]');
    await languageButton.click();
    await page.getByRole("menuitemradio", { name: new RegExp(`^${locale.label}`) }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", locale.language);
    await expect(languageButton).toHaveAccessibleName(locale.trigger);
    await expect(page.getByRole("button", { name: locale.theme })).toBeVisible();
    await languageButton.press("ArrowDown");
    await expect(page.locator('[role="menuitemradio"][aria-checked="true"]')).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(languageButton).toBeFocused();
  }
});
