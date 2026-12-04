import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { routeManifest, type ManifestRole } from "../src/lib/route-manifest";
import { workspaceStorageState } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
// GP is deliberately deferred by product direction. Keep it in the route
// manifest and its focused contracts, but do not let that unfinished workspace
// conceal failures in the six roles currently being prepared for promotion.
// `admin` is excluded too: the door never issues that role without credentials.
const roles = (Object.keys(routeManifest) as ManifestRole[]).filter((role) => role !== "gp" && role !== "admin");
const routes = Object.fromEntries(
  roles.map((role) => [
    role,
    [...new Set(routeManifest[role])].map((route) => `/dashboard/${route}`),
  ]),
) as Record<ManifestRole, string[]>;

async function authorize(page: Page, role: ManifestRole, language = "uz") {
  await page.addInitScript((value) => localStorage.setItem("myrehab_lang", value), language);
  const browser = page.context().browser();
  if (!browser) throw new Error("Playwright browser is unavailable");
  const storageState = await workspaceStorageState(
    browser,
    role === "admin" ? "system_admin" : role,
    apiBase,
    process.env.NEXT_PUBLIC_BASE_PATH ?? "",
  );
  await page.context().addCookies(storageState.cookies);
}

for (const role of roles) {
  test.describe(`${role} complete route audit`, () => {
    test(`all ${role} routes have stable production UI`, async ({ page }, testInfo) => {
      test.setTimeout(180_000);
      await authorize(page, role);
      const consoleErrors: string[] = [];
      const failedResponses: string[] = [];
      page.on("console", message => { if (message.type() === "error") consoleErrors.push(message.text()); });
      page.on("pageerror", error => consoleErrors.push(error.message));
      page.on("response", response => { if (response.status() >= 400) failedResponses.push(`${response.status()} ${response.url()}`); });
      for (const route of routes[role]) {
        consoleErrors.length = 0;
        failedResponses.length = 0;
        await page.goto(route, { waitUntil: "domcontentloaded" });
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.locator("html")).toHaveAttribute("lang", "uz");
        await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
        await expect(page.locator("main")).not.toContainText(/\b(?:AI|backend|API|database|demo|placeholder|fake data|non-mutating preview|evidence boundary)\b/i);
        // Card h3 values include patient names and backend-authored clinical content;
        // those are record data, not interface chrome and must never be translated.
        // Interface chrome read from the accessibility tree by role, not by tag:
        // top headings, every button, every column header and status line.
        const tree = await page.locator("main").ariaSnapshot();
        const interfaceText = tree
          .split(/\r?\n/)
          .map((line) => line.match(/^\s*- (?:heading "(.*)" \[level=[12]\]|button "(.*)"|columnheader "(.*)"|status(?: "(.*)")?)/))
          .filter((match): match is RegExpMatchArray => match !== null)
          .map((match) => match.slice(1).find((value) => value !== undefined) ?? "");
        // "Audit" is also the correct Uzbek product term (for example,
        // "Audit jurnali"), so it cannot serve as evidence of untranslated UI.
        expect(interfaceText.join("\n"), `English interface copy on ${route}`).not.toMatch(/\b(?:Today|Clinical|Patient|Patients|Plan|Progress|Messages|Documents|Settings|Safety|Loading|Open|Create|Search|Assigned|Exercise|Medication|Monitoring|Inbox|Your|My)\b/i);
        const overflow = await page.evaluate(() => ({
          documentWidth: document.documentElement.scrollWidth,
          viewportWidth: document.documentElement.clientWidth,
          offenders: [...document.querySelectorAll<HTMLElement>("body *")]
            .filter((element) => element.getBoundingClientRect().right > document.documentElement.clientWidth + 1)
            .slice(0, 8)
            .map((element) => ({
              tag: element.tagName.toLowerCase(),
              className: element.className,
              right: Math.round(element.getBoundingClientRect().right),
              text: element.textContent?.trim().slice(0, 80),
            })),
        }));
        expect(overflow.documentWidth, `horizontal overflow on ${route}: ${JSON.stringify(overflow)}`).toBeLessThanOrEqual(overflow.viewportWidth);
        const accessibility = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
        expect(accessibility.violations, `accessibility violations on ${route}`).toEqual([]);
        await testInfo.attach(`${role}-${route.split("/").pop()}`, { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
        expect(failedResponses, `failed responses on ${route}`).toEqual([]);
        expect(consoleErrors, `console errors on ${route}`).toEqual([]);
      }
    });
  });
}

test("MyHub fails closed with localized service errors", async ({ context }) => {
  test.setTimeout(90_000);
  const expected = {
    en: "Professional learning could not be loaded.",
    uz: "Kasbiy taʼlimni yuklab boʻlmadi.",
    ru: "Не удалось загрузить профессиональное обучение.",
    "uz-Cyrl": "Касбий таълимни юклаб бўлмади.",
  } as const;
  for (const [language, title] of Object.entries(expected)) {
    const page = await context.newPage();
    await authorize(page, "doctor", language);
    await page.route(/\/doctor\/education\//, async (route) => route.abort("failed"));
    await page.goto("/dashboard/news", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { level: 2, name: title })).toBeVisible();
    await expect(page.locator("main")).not.toContainText(/\b(?:demo|placeholder|fake data|backend|API)\b/i);
    await page.close();
  }
});
