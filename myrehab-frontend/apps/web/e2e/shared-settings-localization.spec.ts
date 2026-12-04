import { expect, test } from "@playwright/test";
import { enterWorkspace } from "./support/workspace-entry";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

test("shared settings localizes the normalized nurse workspace label", async ({ page }) => {
  await enterWorkspace(page, "nurse", new RegExp(`${basePath}/dashboard/nurse$`));

  await page.goto(`${basePath}/dashboard/settings`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Preferences for Shifts & visits" })).toBeVisible();

  await page.getByRole("button", { name: /Language: English/ }).click();
  await page.getByRole("menuitemradio", { name: /Русский/ }).click();

  await expect(page.locator("html")).toHaveAttribute("lang", "ru");
  await expect(page.getByRole("heading", { name: "Настройки для Смены и визиты" })).toBeVisible();
  /* The page now shows the account's own profile, and the seeded synthetic
     account is literally named "Test Patronage Nurse". A person's name is data,
     not a role identifier, so it is excluded before checking that no raw API
     role string ("nurse") reaches the localized page. */
  const profileName = (await page.locator("main h3").first().textContent())?.trim() ?? "";
  const mainText = ((await page.locator("main").textContent()) ?? "").replaceAll(profileName, "");
  expect(profileName.length).toBeGreaterThan(0);
  expect(mainText).not.toMatch(/nurse/i);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
    )
  ).toBe(true);
});
