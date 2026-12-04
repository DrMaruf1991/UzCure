import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// Screenshots of every screen in all four languages, driven through the real UI, into preview/evidence/.
const EVIDENCE = resolve(dirname(fileURLToPath(import.meta.url)), "../../evidence");
mkdirSync(EVIDENCE, { recursive: true });

const LANGUAGES = [
  { plan: "en", ui: "en", generate: "Generate plan", open: "Open the plan for review", skip: "Skip to end" },
  { plan: "ru", ui: "ru", generate: "Сформировать план", open: "Открыть план для проверки", skip: "К концу" },
  { plan: "uz", ui: "uz", generate: "Rejani tuzish", open: "Rejani koʻrib chiqish uchun ochish", skip: "Oxiriga" },
  { plan: "uz-cyrl", ui: "uz-Cyrl", generate: "Режани тузиш", open: "Режани кўриб чиқиш учун очиш", skip: "Охирига" },
] as const;

function guard(page: Page) {
  const offsite: string[] = [];
  const errors: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (!["127.0.0.1", "localhost"].includes(url.hostname) && url.protocol !== "data:") offsite.push(request.url());
  });
  page.on("pageerror", (error) => errors.push(String(error)));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  return { offsite, errors };
}

for (const lang of LANGUAGES) {
  test(`${lang.plan}: case input -> live progression -> plan review`, async ({ page }) => {
    const seen = guard(page);
    await page.goto(`/?ui=${lang.ui}&plan=${lang.plan}&screen=input`);
    await expect(page.locator("main[data-screen=input]")).toBeVisible();
    await expect(page.getByTestId("word-count")).toBeVisible();
    await page.screenshot({ path: `${EVIDENCE}/${lang.plan}-1-case-input.png`, fullPage: true });

    await page.getByRole("button", { name: lang.generate }).click();
    await expect(page.getByTestId("progression")).toBeVisible();
    await page.locator(".replay-bar select").selectOption("10");
    // Mid-run: wait until the recorded authoring call (Call 2) is running.
    await expect(page.locator(".call").nth(1)).toHaveAttribute("data-state", "active", { timeout: 30_000 });
    await expect(page.locator(".call").nth(0)).toHaveAttribute("data-state", "done");
    await page.screenshot({ path: `${EVIDENCE}/${lang.plan}-2-progression-live.png`, fullPage: true });
    await expect(page.locator("body")).not.toContainText("%");

    await page.getByRole("button", { name: lang.skip }).click();
    await expect(page.getByTestId("progression")).toHaveAttribute("data-finished", "true");
    await page.screenshot({ path: `${EVIDENCE}/${lang.plan}-3-progression-complete.png`, fullPage: true });

    await page.getByRole("button", { name: lang.open }).click();
    await expect(page.locator(".workstation")).toBeVisible();
    await page.screenshot({ path: `${EVIDENCE}/${lang.plan}-4-plan-top.png` });
    await page.screenshot({ path: `${EVIDENCE}/${lang.plan}-5-plan-full.png`, fullPage: true });

    await page.addStyleTag({ content: ".topbar{position:static !important}" });
    // Add video flow on the first exercise whose useful video is unavailable.
    const exercise = page.locator("#exercises article.exercise").first();
    await exercise.locator(".btn-add").click();
    await exercise.locator('input[type="url"]').fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    await exercise.locator(".video-flow button[type=submit]").click();
    await expect(exercise.getByTestId("video-preview")).toBeVisible();
    await exercise.locator('.video-preview input[type="checkbox"]').check();
    await exercise.screenshot({ path: `${EVIDENCE}/${lang.plan}-6-add-video-preview.png` });
    await exercise.locator(".video-preview .btn-primary").click();
    await expect(exercise.getByTestId("video-saved")).toBeVisible();
    await expect(page.getByTestId("plan-version")).toContainText("2");

    // Doctor attention section, then the patient preview, as element shots.
    await page.locator("#attention").screenshot({ path: `${EVIDENCE}/${lang.plan}-7-doctor-attention.png` });
    await page.locator("#patient-preview").screenshot({ path: `${EVIDENCE}/${lang.plan}-8-patient-preview.png` });

    expect(seen.offsite, "no request may leave the preview server").toEqual([]);
    expect(seen.errors).toEqual([]);
  });
}

test("narrow screen: workstation stays usable at 390 px", async ({ page }) => {
  const seen = guard(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/?ui=uz&plan=uz&screen=plan`);
  await expect(page.locator(".workstation")).toBeVisible();
  const wide = await page.evaluate(() =>
    [...document.querySelectorAll("body *")]
      .filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
      .slice(0, 8)
      .map((element) => `${element.tagName}.${(element as HTMLElement).className} ${Math.round(element.getBoundingClientRect().right)}`),
  );
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, wide.join(" | ")).toBeLessThanOrEqual(0);
  await page.screenshot({ path: `${EVIDENCE}/uz-9-plan-mobile.png` });
  expect(seen.offsite).toEqual([]);
});
