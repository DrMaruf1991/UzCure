/**
 * REC-001 / REC-002 / REC-004: a failed independent section is SAID to have
 * failed; the rest of the page stays; nothing is substituted; the page states
 * when it loaded its data.
 *
 * Reproduced on 4424f7d4: on Doctor Today a 500 from /triage/today rendered the
 * three triage tiles as "—", exactly as for an unverified doctor whose 403 is
 * expected — a doctor could not tell "no access" from "the service failed", and
 * nothing offered a retry for that section.
 *
 * Real Chrome, real doctor session (local Explore door); only the failing
 * section is answered at the API boundary.
 */
import { expect, test, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";
import en from "../src/locales/en.json";
import ru from "../src/locales/ru.json";
import uz from "../src/locales/uz.json";
import uzCyrl from "../src/locales/uz-Cyrl.json";

const BUNDLES: Record<string, Record<string, string>> = { en, ru, uz, "uz-Cyrl": uzCyrl };

const apiBase = requireApiBase();
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;

async function openDoctor(page: Page, lang: string) {
  await page.goto("/login");
  await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
  const status = await page.evaluate(
    async (base) => (await fetch(`${base}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }) })).status,
    apiBase,
  );
  expect(status).toBe(200);
}

const partial = (page: Page) => page.locator("[data-workspace-content] [data-state='partial']");

for (const lang of LOCALES) {
  test(`a failed triage section is named, the page stays, retry re-requests it (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await openDoctor(page, lang);
    let triageCalls = 0;
    await page.route("**/api/triage/today", (route) => {
      triageCalls += 1;
      return route.fulfill({ status: 500, contentType: "application/json", body: "{}" });
    });
    await page.goto("/dashboard/today");
    const notice = partial(page);
    await expect(notice).toBeVisible({ timeout: 20_000 });
    await expect(notice).toHaveAttribute("role", "status");
    await expect(page.locator("html")).toHaveAttribute("lang", lang === "uz-Cyrl" ? /^uz/ : lang);
    // The page itself is not replaced by an error, and the unaffected roster tile is present.
    await expect(page.locator("[data-workspace-content] [role='alert']")).toHaveCount(0);
    await expect(page.locator("[data-workspace-content] [data-uz-metric-label]").first()).toBeVisible();
    // It names the sections that are missing, in the reader's language (tile labels are the names).
    const tileLabels = await page.locator("[data-workspace-content] [data-uz-metric-label]").allInnerTexts();
    for (const label of tileLabels.slice(1)) await expect(notice).toContainText(label.trim());
    // Retry asks for the failed section again.
    const before = triageCalls;
    await notice.getByRole("button", { name: BUNDLES[lang]["sharedStateRetry"] }).click();
    await expect.poll(() => triageCalls).toBeGreaterThan(before);
    // Time context: a machine-readable load time is shown.
    await expect(page.locator("[data-workspace-content] [data-state='loaded-at'] [datetime]")).toHaveAttribute("datetime", /^\d{4}-\d{2}-\d{2}T/);
  });
}

test("an expected 403 (unverified) is not reported as a failure", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openDoctor(page, "en");
  await page.route("**/api/triage/today", (route) => route.fulfill({ status: 403, contentType: "application/json", body: "{}" }));
  await page.goto("/dashboard/today");
  await expect(page.locator("[data-workspace-content] [data-uz-metric-label]").first()).toBeVisible({ timeout: 20_000 });
  await expect(partial(page)).toHaveCount(0);
});

test("a healthy page shows no partial notice and states when it loaded", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openDoctor(page, "ru");
  await page.goto("/dashboard/today");
  const loaded = page.locator("[data-workspace-content] [data-state='loaded-at']");
  await expect(loaded).toBeVisible({ timeout: 20_000 });
  await expect(partial(page)).toHaveCount(0);
  await expect(loaded).toContainText("Загружено в");
});
