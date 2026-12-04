import { expect, test } from "@playwright/test";

test.describe("public production regressions", () => {
  test("landing does not expose implementation language", async ({ page }) => {
    await page.goto("/");
    const visible = await page.locator("main").innerText();
    expect(visible).not.toMatch(/\b(?:API|backend|Python|Azure|React|Storage|database|demo)\b/i);
  });

  test("Uzbek landing keeps care services and preview labels translated", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("lang", "uz");
    await expect(page.getByText("Toʻlovlar", { exact: true })).toBeVisible();
    await expect(page.getByText("Jonli himoyalangan namoyish ish maydoni · haqiqiy bemor maʼlumotlarisiz", { exact: true })).toBeVisible();
    const integrations = await page.locator("[data-integration-grid]").innerText();
    expect(integrations).not.toMatch(/\b(?:Payments|Schedule|Reports|Messages|Storage|API|Clinics)\b/);
  });

  /* The sign-in page was rebuilt from the approved redesign (42e957da): no
     role selector (the role comes from the server after sign-in), and the
     passwordless workspaces inline in one named group, not behind a dialog.
     Six are entries; the system administrator is named but never entered
     without credentials. */
  test("sign-in exposes six passwordless expert workspaces without expanding page height", async ({ page }) => {
    await page.goto("/login");
    // The retired sign-in signal card, by its heading (a hook no element carries could not fail).
    await expect(page.getByText("Seven protected workspaces", { exact: true })).toHaveCount(0);
    const workspaces = page.getByRole("group", { name: "Explore all six workspaces" });
    await expect(workspaces).toBeVisible();
    await expect(workspaces.locator("[data-workspace-role]")).toHaveCount(6);
    await expect(workspaces.getByRole("button", { name: "General practitioner", exact: true })).toBeVisible();
    await expect(workspaces.getByRole("button", { name: "System administrator", exact: true })).toHaveCount(0);
    await expect(page.getByText("without a phone number or password", { exact: false })).toBeVisible();
    await expect(page.getByText("no real patient data", { exact: false })).toBeVisible();
    const dimensions = await page.evaluate(() => ({ clientHeight: document.documentElement.clientHeight, scrollHeight: document.documentElement.scrollHeight }));
    expect(dimensions.scrollHeight).toBeLessThanOrEqual(dimensions.clientHeight + 1);
  });

  test("Uzbek sign-in localizes the interactive form and all seven role actions", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await page.goto("/login");
    await expect(page.getByRole("tab", { name: "Kirish", exact: true })).toBeVisible();
    await expect(page.locator('select[name="role"]')).toHaveAccessibleName("Rol");
    await expect(page.locator('select[name="role"]')).toBeVisible();
    await expect(page.locator('select[name="role"] [value]')).toHaveCount(7);
    const launcher = page.getByRole("button", { name: "Yetti ish maydonining barchasini koʻrish" });
    await launcher.click();
    const dialog = page.getByRole("dialog", { name: "Yetti ish maydonining barchasini koʻrish" });
    await expect(dialog.locator("[data-workspace-role]")).toHaveCount(7);
    await expect(dialog.getByRole("button", { name: "Umumiy amaliyot shifokori", exact: true })).toBeVisible();
    await expect(dialog).toContainText("Telefon raqami yoki parolsiz");
  });

  test("Uzbek sign-in never exposes backend or network wording", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await page.route("**/auth/login", async (route) => route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "Database API connection failed" } }),
    }));
    await page.goto("/login");
    await page.getByLabel("Telefon raqami").fill("+998901234567");
    await page.getByLabel("Parol").fill("incorrect-password");
    await page.getByRole("button", { name: "Xavfsiz kirish" }).click();
    const alert = page.locator("#auth-form-error");
    await expect(alert).toContainText("Bu maʼlumotlar bilan tizimga kira olmadik.");
    await expect(alert).not.toContainText(/Database|API|connection|failed/i);
  });

  test("Uzbek access request uses localized success copy instead of backend text", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("myrehab_lang", "uz"));
    await page.route("**/auth/register", async (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ registration_id: "reg-localized", message: "OTP sent by backend API" }),
    }));
    await page.goto("/login");
    await page.getByRole("tab", { name: "Kirish huquqini soʻrash" }).click();
    await page.getByLabel("Toʻliq ism").fill("Sinov Bemor");
    await page.getByLabel("Telefon raqami").fill("+998901234567");
    await page.getByLabel("Parol").fill("safe-password");
    await page.getByRole("button", { name: "Roʻyxatdan oʻtish va telefonni tasdiqlash" }).click();
    const status = page.locator("#auth-form-error");
    await expect(status).toContainText("Tasdiqlash kodi yuborildi.");
    await expect(status).not.toContainText(/OTP|backend|API/i);
  });

  test("sign-in remains vertically stable on a Chromebook-sized laptop", async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.addInitScript(() => {
      localStorage.setItem("myrehab_lang", "uz");
      (window as Window & { __uzcureCls?: number }).__uzcureCls = 0;
      new PerformanceObserver((entries) => {
        for (const entry of entries.getEntries() as Array<PerformanceEntry & { hadRecentInput?: boolean; value?: number }>) {
          if (!entry.hadRecentInput) (window as Window & { __uzcureCls?: number }).__uzcureCls! += entry.value ?? 0;
        }
      }).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto("/login");
    await page.waitForTimeout(1500);
    const cls = await page.evaluate(() => (window as Window & { __uzcureCls?: number }).__uzcureCls ?? 0);
    expect(cls).toBeLessThan(0.02);
    const dimensions = await page.evaluate(() => ({
      clientHeight: document.documentElement.clientHeight,
      scrollHeight: document.documentElement.scrollHeight,
      horizontalOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    }));
    expect(dimensions.scrollHeight).toBeLessThanOrEqual(dimensions.clientHeight + 1);
    expect(dimensions.horizontalOverflow).toBe(0);
  });

  test("sign-in is a stable single-screen flow on desktop, laptop, and tablet", async ({ page }) => {
    for (const locale of ["en", "uz", "ru", "uz-Cyrl"]) {
      for (const viewport of [
        { width: 1440, height: 900 },
        { width: 1280, height: 673 },
        { width: 1024, height: 768 },
        { width: 834, height: 1112 },
      ]) {
        await page.setViewportSize(viewport);
        await page.goto("/login");
        await page.evaluate((code) => localStorage.setItem("myrehab_lang", code), locale);
        await page.reload();
        await expect(page.locator("html")).toHaveAttribute("lang", locale);
        const card = page.locator("[data-sign-in-card]");
        await expect(card).toHaveCSS("position", "static");
        await expect(page.getByText("Seven protected workspaces", { exact: true })).toHaveCount(0);
        await page.evaluate(() => window.scrollTo({ top: 320, behavior: "instant" }));
        await page.waitForTimeout(50);
        const dimensions = await page.evaluate(() => ({
          clientHeight: document.documentElement.clientHeight,
          scrollHeight: document.documentElement.scrollHeight,
          horizontalOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          scrollY: window.scrollY,
        }));
        expect(dimensions.scrollHeight).toBeLessThanOrEqual(dimensions.clientHeight + 1);
        expect(dimensions.horizontalOverflow).toBe(0);
        expect(dimensions.scrollY).toBe(0);
        const launcher = page.locator("[data-workspace-preview-action]");
        await launcher.click();
        const dialog = page.locator("[data-workspace-picker]");
        await expect(dialog).toBeVisible();
        await expect(dialog.locator("[data-workspace-role]")).toHaveCount(7);
        const dialogBox = await dialog.boundingBox();
        expect(dialogBox).not.toBeNull();
        expect(dialogBox!.y).toBeGreaterThanOrEqual(0);
        expect(dialogBox!.y + dialogBox!.height).toBeLessThanOrEqual(viewport.height + 1);
        const openDimensions = await page.evaluate(() => ({
          clientHeight: document.documentElement.clientHeight,
          scrollHeight: document.documentElement.scrollHeight,
          horizontalOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          scrollY: window.scrollY,
        }));
        expect(openDimensions.scrollHeight).toBeLessThanOrEqual(openDimensions.clientHeight + 1);
        expect(openDimensions.horizontalOverflow).toBe(0);
        expect(openDimensions.scrollY).toBe(0);
        await page.keyboard.press("Escape");
        await expect(dialog).not.toBeVisible();
      }
    }
  });

  test("request-access and verification states remain single-screen on a short laptop", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 673 });
    await page.route("**/auth/register", async (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ registration_id: "reg-single-screen", message: "Verification code sent" }),
    }));
    const expectSingleScreen = async () => {
      const dimensions = await page.evaluate(() => ({
        clientHeight: document.documentElement.clientHeight,
        scrollHeight: document.documentElement.scrollHeight,
        horizontalOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      }));
      expect(dimensions.scrollHeight).toBeLessThanOrEqual(dimensions.clientHeight + 1);
      expect(dimensions.horizontalOverflow).toBe(0);
    };

    for (const locale of ["en", "uz", "ru", "uz-Cyrl"]) {
      await page.goto("/login");
      await page.evaluate((code) => localStorage.setItem("myrehab_lang", code), locale);
      await page.reload();
      await page.locator('[role="tab"]').nth(1).click();
      await expectSingleScreen();
    }
    await page.evaluate(() => localStorage.setItem("myrehab_lang", "en"));
    await page.reload();
    await page.getByRole("tab", { name: "Request access" }).click();
    await page.getByLabel("Full name").fill("Single Screen Test");
    await page.getByLabel("Phone number").fill("+998901234567");
    await page.getByLabel("Password").fill("safe-password");
    await page.getByRole("button", { name: "Register and verify phone" }).click();
    await expect(page.getByText("Enter SMS code")).toBeVisible();
    await expectSingleScreen();
  });

  test("empty sign-in is stopped at the form and identifies the invalid fields", async ({ page }) => {
    let loginRequests = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().includes("/auth/login")) loginRequests += 1;
    });
    await page.goto("/login");
    await page.getByRole("button", { name: "Sign in securely" }).click();
    await expect(page.getByLabel("Phone number")).toHaveAttribute("aria-invalid", "true");
    await expect(page.getByLabel("Password")).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#auth-form-error")).toHaveRole("alert");
    await expect(page.locator("#auth-form-error")).toContainText("phone number");
    expect(loginRequests).toBe(0);
  });
});
