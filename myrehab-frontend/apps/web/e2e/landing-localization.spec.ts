import { expect, test } from "@playwright/test";

const localized = [
  { code: "uz", heading: "Shifoxonadan chiqqandan toʻliq tiklanishgacha toʻgʻri reabilitatsiya." },
  { code: "ru", heading: "Правильная реабилитация — от выписки до полного восстановления." },
  { code: "uz-Cyrl", heading: "Шифохонадан чиққандан тўлиқ тикланишгача тўғри реабилитация." },
] as const;

const unintendedEnglish = [
  "Medical-grade rehabilitation workspace", "Clinical control room", "Clinical capabilities",
  "Platform preview", "Automatic reminders", "Clinic subscriptions", "Questions",
  "Sign in securely", "View doctor workspace", "Loading price", "Pricing on request", "Custom",
];
const mojibakeMarkers = [
  [0xc3, 0x82], [0xc3, 0x83], [0xe2, 0x20ac], [0xd0, 0x00], [0xd1, 0x00],
  [0x432, 0x0402], [0xfffd, 0x00],
].map((points) => String.fromCharCode(...points.filter(Boolean)));

for (const locale of localized) {
  test(`${locale.code} landing has complete localized public copy`, async ({ page }) => {
    await page.addInitScript((code) => localStorage.setItem("myrehab_lang", code), locale.code);
    await page.goto("/", { waitUntil: "domcontentloaded" });
    const main = page.locator("main");
    await expect(page.getByRole("heading", { level: 1, name: locale.heading })).toBeVisible();
    const text = await main.innerText();
    for (const phrase of unintendedEnglish) expect(text, `${locale.code} leaked: ${phrase}`).not.toContain(phrase);
    for (const marker of mojibakeMarkers) expect(text).not.toContain(marker);
    expect(await page.evaluate(() => document.documentElement.lang)).toBe(locale.code);
  });
}

test("stored locale is applied before public content becomes visible", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Shifoxonadan chiqqandan/);
  expect(await page.getByRole("heading", { level: 1 }).innerText()).not.toContain("Rehabilitation done right");
});
