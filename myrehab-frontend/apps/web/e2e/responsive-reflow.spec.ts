import { expect, test, type Page } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api";

const workspaces = [
  { role: "doctor", route: "inbox" },
  { role: "patient", route: "patient-today" },
  { role: "caregiver", route: "caregiver-reminders" },
  { role: "nurse", route: "nurse-home-visits" },
  { role: "gp", route: "gp-follow-ups" },
  { role: "clinic_admin", route: "clinic-requests" },
] as const;

async function expectUsableReflow(page: Page) {
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  const layout = await page.evaluate(() => {
    const viewportWidth = document.documentElement.clientWidth;
    const overflowing = [...document.body.querySelectorAll<HTMLElement>("*")].flatMap((element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      if (style.position === "fixed" || style.position === "sticky") return [];
      return rect.right > viewportWidth + 1 || rect.left < -1
        ? [`${element.tagName.toLowerCase()}.${element.className}:${Math.round(rect.left)}..${Math.round(rect.right)}`]
        : [];
    });
    return {
      documentOverflow: document.documentElement.scrollWidth - viewportWidth,
      overflowing: overflowing.slice(0, 10),
      undersizedTargets: [...document.querySelectorAll<HTMLElement>(
        'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[role="button"]',
      )].flatMap((element) => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        const visible = style.visibility !== "hidden" && style.display !== "none" && rect.width > 0 && rect.height > 0;
        const isCollapsedSkipLink = element.matches('a[href="#uz-main"]') && rect.width <= 1 && rect.height <= 1;
        return visible && !isCollapsedSkipLink && (rect.width < 24 || rect.height < 24)
          ? [`${element.tagName.toLowerCase()}:${Math.round(rect.width)}x${Math.round(rect.height)}`]
          : [];
      }),
    };
  });
  expect(layout, "content must reflow without horizontal page scrolling").toEqual({
    documentOverflow: 0,
    overflowing: [],
    undersizedTargets: [],
  });

  for (let index = 0; index < 12; index += 1) {
    await page.keyboard.press("Tab");
    const focused = await page.evaluate(() => {
      const element = document.activeElement as HTMLElement | null;
      if (!element || element === document.body) return null;
      const rect = element.getBoundingClientRect();
      const center = document.elementFromPoint(
        Math.min(window.innerWidth - 1, Math.max(0, rect.left + rect.width / 2)),
        Math.min(window.innerHeight - 1, Math.max(0, rect.top + rect.height / 2)),
      );
      return {
        height: rect.height,
        left: rect.left,
        top: rect.top,
        width: rect.width,
        viewportHeight: window.innerHeight,
        viewportWidth: window.innerWidth,
        unobscured: center === element || Boolean(center && element.contains(center)),
      };
    });
    if (!focused) continue;
    expect(focused.left).toBeGreaterThanOrEqual(-1);
    expect(focused.width).toBeGreaterThanOrEqual(24);
    expect(focused.height).toBeGreaterThanOrEqual(24);
    expect(focused.left + focused.width).toBeLessThanOrEqual(focused.viewportWidth + 1);
    expect(focused.top).toBeGreaterThanOrEqual(-1);
    expect(focused.top + focused.height).toBeLessThanOrEqual(focused.viewportHeight + 1);
    expect(focused.unobscured).toBe(true);
  }
}

test.describe.configure({ mode: "serial" });

for (const width of [640, 320] as const) {
  for (const locale of ["ru", "uz-Cyrl"] as const) {
    test(`${width}px reflow remains usable for representative ${locale} workspaces`, async ({ browser }) => {
      test.setTimeout(120_000);
      for (const workspace of workspaces) {
        const context = await workspaceContext(browser, workspace.role, apiBase, basePath, locale);
        const page = await context.newPage();
        await page.setViewportSize({ width, height: 800 });
        await page.goto(`${basePath}/dashboard/${workspace.route}`, { waitUntil: "domcontentloaded" });
        await page.waitForLoadState("load");
        await expect(page.locator("html")).toHaveAttribute("lang", locale);
        await expectUsableReflow(page);
        await context.close();
      }
    });
  }
}

for (const width of [320, 390, 768] as const) {
  for (const locale of ["en", "uz", "ru", "uz-Cyrl"] as const) {
    test(`patient today has complete ${locale} reflow at ${width}px`, async ({ browser }) => {
      const context = await workspaceContext(browser, "patient", apiBase, basePath, locale);
      const page = await context.newPage();
      await page.setViewportSize({ width, height: 800 });
      await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      await page.waitForLoadState("load");
      await expect(page.locator("html")).toHaveAttribute("lang", locale);
      await expectUsableReflow(page);
      await context.close();
    });
  }
}
