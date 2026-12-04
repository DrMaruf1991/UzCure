import { expect, test } from "@playwright/test";
import { API_GLOB, apiPath } from './support/local-api';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const dashboardRoutes = [
  "/dashboard",
  "/dashboard/admin",
  "/dashboard/caregiver",
  "/dashboard/clinic",
  "/dashboard/nurse",
  "/dashboard/today",
  "/dashboard/patients",
  "/dashboard/composer",
  "/dashboard/inbox",
  "/dashboard/mdt",
  "/dashboard/audit",
  "/dashboard/patient-chart",
  "/dashboard/monitoring",
  "/dashboard/settings",
  "/dashboard/news",
  "/dashboard/patient-today",
  "/dashboard/patient-plan",
  "/dashboard/patient-progress",
  "/dashboard/patient-messages",
  "/dashboard/patient-documents",
  "/dashboard/patient-family",
  "/dashboard/patient-settings",
  "/dashboard/patient-teleconsult",
  "/dashboard/patient-notifications",
  "/dashboard/patient-mydisease",
  "/dashboard/nurse-today",
  "/dashboard/nurse-patients",
  "/dashboard/nurse-home-visits",
  "/dashboard/nurse-alerts",
  "/dashboard/nurse-documentation",
  "/dashboard/caregiver-today",
  "/dashboard/caregiver-plan",
  "/dashboard/caregiver-reminders",
  "/dashboard/caregiver-progress",
  "/dashboard/caregiver-red-flags",
  "/dashboard/admin-dashboard",
  "/dashboard/admin-users-mgmt",
  "/dashboard/admin-doctors",
  "/dashboard/admin-audit",
  "/dashboard/admin-clinics-network",
  "/dashboard/admin-clinic-admins",
  "/dashboard/admin-analytics",
  "/dashboard/clinic-dashboard",
  "/dashboard/clinic-patients",
  "/dashboard/clinic-doctors",
  "/dashboard/clinic-requests",
  "/dashboard/clinic-reports",
  // Family practice — the seventh workspace.
  "/dashboard/gp-today",
  "/dashboard/gp-population",
  "/dashboard/gp-newly-enrolled",
  "/dashboard/gp-patients",
  "/dashboard/gp-returning-home",
  "/dashboard/gp-follow-ups",
  "/dashboard/gp-care-plans",
  "/dashboard/gp-alerts",
];

const routes = [
  "/",
  "/login",
  // Reached by a user holding a password an administrator issued: the API
  // refuses every workspace call until they replace it, so this page is the
  // only thing that session can open. It is swept with the other unauthenticated
  // entry points because that is exactly how it is served.
  "/password-change",
  "/doctor-preview",
  "/doctor-preview/settings",
  "/doctor-preview/session",
  ...dashboardRoutes,
];

const expectedPathname = (route: string) => {
  if (route === "/") return basePath || "/";
  return `${basePath}${route}`;
};

const mojibakePattern = new RegExp([
  "\\u0420\\u0406\\u0420",
  "\\u0432\\u0402",
  "\\u0412\\u00b7",
  "\\ufffd",
  "\\u00c3",
  "\\u00c2",
  "\\u00e2\\u20ac",
  "\\u00d0",
  "\\u00d1",
].join("|"));
const suspiciousCopyPattern = /\?{3,}|\s\?\?\s/;

test.describe("full React route sweep", () => {
  test.beforeEach(async ({ page }) => {
    // This sweep owns the anonymous route shell. Its expected authentication
    // boundary must exist without a backend process; unexpected API requests
    // still reach the network/error assertions rather than receiving fake data.
    await page.route(API_GLOB, route => apiPath(route.request().url()) === '/auth/session-context'
      ? route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ detail: 'Not authenticated' }) })
      : route.continue());
  });
  for (const route of routes) {
    test(`${route} keeps route, landmark, layout, and network invariants`, async ({ page }, testInfo) => {
      testInfo.setTimeout(60_000);
      const consoleErrors: string[] = [];
      const badResponses: string[] = [];
      const failedRequests: string[] = [];
      page.on("console", message => {
        const text = message.text();
        if (message.type() === "error" && !/401 \(Unauthorized\)|404 \(Not Found\)/.test(text)) consoleErrors.push(text);
      });
      page.on("pageerror", error => consoleErrors.push(error.message));
      page.on("requestfailed", request => failedRequests.push(`${request.failure()?.errorText ?? "failed"} ${request.url()}`));
      page.on("response", response => {
        const url = response.url();
        if (response.status() >= 400 && !url.includes("/auth/session-context")) badResponses.push(`${response.status()} ${url}`);
      });

      const response = await page.goto(`${basePath}${route}`, { waitUntil: "domcontentloaded" });
      await page.waitForLoadState("load", { timeout: 15_000 }).catch(() => {});
      await page.waitForTimeout(800);

      expect(response?.status()).toBe(200);
      expect(new URL(page.url()).pathname).toBe(expectedPathname(route));
      await expect(page.locator("main")).toHaveCount(1);
      // Exactly one, not merely at least one: the workspace shell owns the route
      // heading, so a gate that also renders an h1 gives heading-level navigation
      // two competing page titles.
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
      const hiddenInteractive = await page.locator('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[role="button"]').evaluateAll(elements => elements.flatMap((element, index) => {
        // A visually clipped native checkbox is operated through its label;
        // measure that real hit target, not its 1px accessibility control.
        const target = element instanceof HTMLInputElement && element.type === 'checkbox'
          && getComputedStyle(element).clip === 'rect(0px, 0px, 0px, 0px)'
          ? element.labels?.[0] ?? element : element;
        const rect = target.getBoundingClientRect();
        const style = getComputedStyle(element);
        const visible = style.visibility !== "hidden" && style.display !== "none" && style.clipPath !== "inset(50%)" && rect.width > 0 && rect.height > 0;
        return visible && (rect.width < 40 || rect.height < 40) ? [`${index}:${element.tagName}:${Math.round(rect.width)}x${Math.round(rect.height)}`] : [];
      }));
      expect(hiddenInteractive).toEqual([]);
      expect(await page.evaluate(pattern => new RegExp(pattern).test(document.body.innerText), mojibakePattern.source)).toBe(false);
      expect(await page.evaluate(pattern => new RegExp(pattern).test(document.body.innerText), suspiciousCopyPattern.source)).toBe(false);

      const currentOrigin = new URL(page.url()).origin;
      const legacyLinks = await page.locator("a[href]").evaluateAll((links, context) => links
        .map(link => (link as HTMLAnchorElement).href)
        .filter(href => /\.html(?:$|[#?])/.test(href) || (href.startsWith("https://uzcure.com") && !href.startsWith(context.origin)))
        .filter(href => context.route === "/" ? href !== `${context.origin}/` && href !== "https://uzcure.com/" : true), { origin: currentOrigin, route });
      expect(legacyLinks).toEqual([]);
      // Keep the request URL beside the browser symptom. A resource failure also
      // emits a generic console error, and asserting that first used to hide the
      // endpoint that actually failed in CI evidence.
      expect({ badResponses, failedRequests, consoleErrors }).toEqual({
        badResponses: [],
        failedRequests: [],
        consoleErrors: [],
      });
      await page.screenshot({ path: testInfo.outputPath(`${route === "/" ? "home" : route.slice(1).replaceAll("/", "__")}.png`), fullPage: true });
    });
  }
});
