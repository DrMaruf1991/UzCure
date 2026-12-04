import { expect, test } from "@playwright/test";

for (const route of ["/", "/login"]) {
  test(`${route} preserves UzCure public identity invariants`, async ({ page }, testInfo) => {
    const consoleErrors: string[] = [];
    const failedRequests: string[] = [];
    const badResponses: string[] = [];

    page.on("console", message => {
      const text = message.text();
      if (message.type() === "error" && !/401|404/.test(text)) consoleErrors.push(text);
    });
    page.on("pageerror", error => consoleErrors.push(error.message));
    page.on("requestfailed", request => failedRequests.push(`${request.failure()?.errorText ?? "failed"} ${request.url()}`));
    page.on("response", response => {
      if (response.status() >= 400 && !response.url().includes("/auth/session-context")) badResponses.push(`${response.status()} ${response.url()}`);
    });

    const response = await page.goto(route, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("load", { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(600);

    expect(response?.status()).toBe(200);
    await expect(page.locator("main")).toHaveCount(1);
    await expect(page.getByRole("heading", { level: route === "/" ? 1 : 2 }).first()).toBeVisible();
    await expect(page.getByText("UzCure").first()).toBeVisible();
    if (route === "/") {
      await expect(page.locator("[data-ecg-trace]").first()).toBeVisible();
      await expect(page.locator("[data-ecg-trace]")).toHaveCount(1);
      await expect(page.locator("[data-ecg-trace][data-ecg-running]")).toBeVisible();
      /* The retired "live rehabilitation performance" block (53c99325), by its
         own words: a hook no element carries could not fail. */
      await expect(page.getByText("Live rehabilitation performance", { exact: true })).toHaveCount(0);
      await expect(page.getByText("A calm ECG rhythm for the whole care pathway.", { exact: true })).toHaveCount(0);
      await expect(page.getByText("Family").first()).toBeVisible();
      // Prices are server-authoritative now (/public/landing-data), so this
      // waits for the catalogue rather than asserting a literal the page owns.
      await expect(page.locator("[data-pricing-plan] [data-plan-price]").first()).toHaveText("$30/mo", { timeout: 15_000 });
      // The retired figures contradicted the server catalogue; they must not
      // reappear if someone re-hardcodes a price.
      const bodyText = await page.locator("body").innerText();
      expect(bodyText).not.toContain("290 000");
      expect(bodyText).not.toContain("590 000");
      await expect(page.getByText("Starter")).toBeVisible();
      // "Pro", not "Growth". The tier whose planId is literally `pro` was
      // displayed as "Growth", so the API, the billing rule and the reward
      // ledger all said one thing and the only text a visitor could read said
      // another. The label was renamed to match the identifier in all four
      // languages; "Pro" stays untranslated because it is the tier NAME, while
      // its neighbours (Starter, Clinics) are descriptive words.
      await expect(page.getByText("Pro").first()).toBeVisible();
      await expect(page.getByText("Clinics").first()).toBeVisible();
      await expect(page.getByText("Custom").first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "Plan generation that is clinical, traceable, and multilingual." })).toBeVisible();
      for (const text of ["Stroke recovery", "Knee surgery", "Lumbar pain", "After stroke", "Doctor review gate"]) {
        await expect(page.getByText(text, { exact: true })).toBeVisible();
      }
    } else {
      // The redesigned sign-in (42e957da): the passwordless workspaces inline, in one named group.
      await expect(page.getByRole("group", { name: "Explore all six workspaces" })).toBeVisible();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    expect(consoleErrors).toEqual([]);
    expect(badResponses).toEqual([]);
    expect(failedRequests).toEqual([]);
    await page.screenshot({ path: testInfo.outputPath(`${route === "/" ? "home" : "login"}.png`), fullPage: true });
  });
}
