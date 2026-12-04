import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { uzcureCopy } from "../src/lib/uzcure-copy";

const basePath=process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const pagePath=`${basePath}/`;

test("renders without browser, layout, or accessibility failures", async ({ page }, testInfo) => {
  const errors:string[]=[];
  const failedResponses:string[]=[];
  page.on("console", message => { if (message.type()==="error") errors.push(message.text()); });
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => { if (response.status()>=400) failedResponses.push(`${response.status()} ${response.url()}`); });
  const response=await page.goto(pagePath);
  expect(response?.status()).toBe(200);
  /* The landing was rebuilt from the approved redesign (2026-09-23): its
     heading and promise are read from the copy the page renders, so a copy
     change cannot leave this asserting retired text. */
  const hero=uzcureCopy.en.landing.hero;
  await expect(page.getByRole("heading",{ level:1 })).toHaveText(`${hero.titleLead}${hero.titleAccent}${hero.titleTail}`);
  await expect(page.getByText(hero.body,{ exact:true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  expect(errors).toEqual([]);
  expect(failedResponses).toEqual([]);
  const assets=await page.locator('script[src],link[rel="stylesheet"][href]').evaluateAll(elements => elements.map(element => element.getAttribute("src") ?? element.getAttribute("href")).filter((value):value is string => Boolean(value)));
  expect(assets.length).toBeGreaterThan(0);
  for (const asset of assets) expect(new URL(asset,"http://127.0.0.1:3100").pathname).toMatch(new RegExp(`^${basePath}/_next/`));
  /* The first Tab stop is the brand link home. Its name is read from the copy
     the page renders (uzcureCopy.landing.nav.home): the landing rebuild
     (201504aa, 2026-09-23) renamed it from "UzCure clinical platform overview". */
  const home=page.getByRole("link",{ name:uzcureCopy.en.landing.nav.home, exact:true });
  await page.keyboard.press("Tab");
  await expect(home).toBeFocused();
  expect(await home.evaluate(element => getComputedStyle(element).outlineStyle)).toBe("solid");
  await page.emulateMedia({ reducedMotion:"reduce" });
  expect(await page.locator("html").evaluate(element => getComputedStyle(element).scrollBehavior)).toBe("auto");
  const accessibility=await new AxeBuilder({ page }).withTags(["wcag2a","wcag2aa","wcag21a","wcag21aa"]).analyze();
  expect(accessibility.violations).toEqual([]);
  await page.screenshot({ path:testInfo.outputPath("foundation-full-page.png"), fullPage:true });
});

test("serves explicit privacy and platform contracts", async ({ request }) => {
  const pageResponse=await request.get(pagePath);
  expect(pageResponse.headers()["cache-control"]).toMatch(/private, no-store|public, must-revalidate, max-age=30|no-cache, no-store, must-revalidate/);
  expect(pageResponse.headers()["x-content-type-options"]).toBe("nosniff");
  expect(pageResponse.headers()["x-frame-options"]).toBe("DENY");
  expect(pageResponse.headers()["referrer-policy"]).toBe("strict-origin-when-cross-origin");
  expect(pageResponse.headers()["permissions-policy"]).toContain("camera=()");
  const missing=await request.get(`${basePath}/route-that-must-not-exist`);
  expect(missing.status()).toBe(404);
  expect(missing.headers()["content-type"]).toContain("text/html");
  const health=await request.get(`${basePath}/api/platform-health`);
  expect(health.status()).toBe(200);
  expect(health.headers()["cache-control"]).toMatch(/private, no-store|public, must-revalidate, max-age=30|no-cache, no-store, must-revalidate/);
  expect(await health.json()).toMatchObject({ status: "ok", surface: "web" });
});

test("doctor candidate is responsive, accessible, and routes to React workflows", async ({ page }, testInfo) => {
  const errors:string[]=[];
  const failedResponses:string[]=[];
  page.on("console", message => { if (message.type()==="error") errors.push(message.text()); });
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => { if (response.status()>=400) failedResponses.push(`${response.status()} ${response.url()}`); });
  const response=await page.goto(`${basePath}/doctor-preview`);
  expect(response?.status()).toBe(200);
  await expect(page.getByRole("heading",{ level:1, name:/Clinical clarity/ })).toBeVisible();
  await expect(page.getByText("Zero PHI connected")).toBeVisible();
  await expect(page.getByText("This preview does not consume authentication, clinical APIs, or PHI.",{ exact:true })).toBeVisible();
  await expect(page.getByRole("link",{ name:"Open Today in React workspace" })).toHaveAttribute("href",`${basePath}/dashboard/today`);
  await expect(page.getByRole("link",{ name:"Open My patients in React workspace" })).toHaveAttribute("href",`${basePath}/dashboard/patients`);
  await expect(page.getByRole("link",{ name:"Open Plan composer in React workspace" })).toHaveAttribute("href",`${basePath}/dashboard/composer`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  expect(errors).toEqual([]);
  expect(failedResponses).toEqual([]);
  const accessibility=await new AxeBuilder({ page }).withTags(["wcag2a","wcag2aa","wcag21a","wcag21aa"]).analyze();
  expect(accessibility.violations).toEqual([]);
  await page.screenshot({ path:testInfo.outputPath("doctor-preview-full-page.png"), fullPage:true });
});

test("doctor candidate preserves keyboard access, readable content, and 44px targets at 320px", async ({ page }, testInfo) => {
  await page.setViewportSize({ width:320, height:800 });
  const response=await page.goto(`${basePath}/doctor-preview`);
  expect(response?.status()).toBe(200);
  await expect(page.getByText("Design proof",{ exact:true })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.locator("[data-skip-link]")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#doctor-main")).toBeFocused();
  const assertTargetSizes=async () => {
    const targets=page.locator('a[href],button:not([disabled]),input,select,textarea,[role="button"]');
    const undersized:string[]=[];
    for (let index=0;index<await targets.count();index++) {
      const box=await targets.nth(index).boundingBox();
      expect(box,`target ${index} must be rendered`).not.toBeNull();
      if (box!.height<44||box!.width<44) undersized.push(`${index}:${Math.round(box!.width)}x${Math.round(box!.height)}`);
      await targets.nth(index).focus();
      expect(await targets.nth(index).evaluate(element => getComputedStyle(element).outlineStyle),`target ${index} needs visible focus`).toBe("solid");
    }
    expect(undersized,"every interactive target must be at least 44x44px").toEqual([]);
  };
  await assertTargetSizes();
  expect(await page.evaluate(() => document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  await expect(page.getByRole("link",{ name:"Open Plan composer in React workspace" })).toBeVisible();
  await page.screenshot({ path:testInfo.outputPath("doctor-preview-320.png"), fullPage:true });
  await page.evaluate(() => { document.documentElement.style.fontSize="200%"; });
  await assertTargetSizes();
  const clipped=await /* Every element of the workspace, not a hand-picked list of tags and classes. */
  page.locator("#doctor-main *").evaluateAll(elements => elements.flatMap(element => {
    const rect=element.getBoundingClientRect();
    const style=getComputedStyle(element);
    const hidden=style.display==="none"||style.visibility==="hidden";
    return !hidden&&(rect.left < -1 || rect.right > window.innerWidth + 1 || element.scrollWidth > element.clientWidth + 1) ? [`${element.tagName}.${element.className}:${Math.round(rect.left)}..${Math.round(rect.right)}:${element.clientWidth}/${element.scrollWidth}`] : [];
  }));
  expect(clipped,"key content must remain inside the viewport at 200% text size").toEqual([]);
  const clippedCards=await page.locator("[data-workflow-card]").evaluateAll(cards => cards.flatMap(card => card.scrollHeight > card.clientHeight + 1 ? [`${card.clientHeight}/${card.scrollHeight}`] : []));
  expect(clippedCards,"workflow cards must grow rather than clip scaled content").toEqual([]);
  const composer=page.getByRole("link",{ name:"Open Plan composer in React workspace" });
  await composer.scrollIntoViewIfNeeded();
  await expect(composer).toBeVisible();
  await page.screenshot({ path:testInfo.outputPath("doctor-preview-320-text-200.png"), fullPage:true });
});

test("doctor candidate keeps all mobile section navigation visible and destinations unobscured", async ({ page }) => {
  await page.setViewportSize({ width:320, height:800 });
  await page.goto(`${basePath}/doctor-preview`);
  const rail=page.getByRole("complementary",{ name:"Preview sections" });
  const nav=rail.getByRole("navigation");
  expect(await nav.evaluate(element => element.scrollWidth<=element.clientWidth)).toBe(true);
  for (const href of ["#overview","#workflows","#migration"]) {
    const link=rail.locator(`[href="${href}"]`);
    await expect(link).toBeInViewport();
    await link.click();
    await expect.poll(async () => {
      const target=await page.locator(href).boundingBox();
      const railBox=await rail.boundingBox();
      return target&&railBox ? target.y>=railBox.y+railBox.height-1 : false;
    }).toBe(true);
  }
});

test("doctor settings preserves the real device-preference contract", async ({ page }, testInfo) => {
  const errors: string[] = [];
  const failedResponses: string[] = [];
  page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => { if (response.status() >= 400) failedResponses.push(`${response.status()} ${response.url()}`); });
  const response = await page.goto(`${basePath}/doctor-preview/settings`);
  expect(response?.status()).toBe(200);
  await expect(page.getByRole("heading", { name: "A workspace that fits the way you work." })).toBeVisible();
  await expect(page.getByText("They never change clinical records or send data to the server.")).toBeVisible();
  await expect(page.locator("#doctor-settings-language")).toHaveValue("en");
  await page.getByLabel("Workspace language").selectOption("uz");
  await page.getByRole("radio", { name: "Dark" }).check();
  await page.getByRole("radio", { name: "Extra large" }).check();
  await expect(page.getByRole("status")).toHaveText("Preference saved on this device.");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("html")).toHaveAttribute("data-font-size", "xlarge");
  expect(await page.evaluate(() => ({
    language: localStorage.getItem("uzcure.lang"),
    theme: localStorage.getItem("uzcure.theme"),
    font: localStorage.getItem("uzcure.fontsize"),
    legacyLanguage: localStorage.getItem("myrehab_lang"),
    legacyTheme: localStorage.getItem("myrehab.theme"),
    legacyFont: localStorage.getItem("myrehab.fontsize"),
  }))).toEqual({ language: "uz", theme: "dark", font: "xlarge", legacyLanguage: null, legacyTheme: null, legacyFont: null });
  await page.reload();
  expect(await page.evaluate(() => localStorage.getItem("uzcure.lang"))).toBe("uz");
  await expect(page.locator("#doctor-settings-language")).toHaveValue("uz");
  // The page now reads its words from the locale files (FE-8), so the stored
  // language is honoured after the reload: the choices are named in Uzbek.
  await expect(page.getByRole("heading", { name: "Ishlash uslubingizga mos ish maydoni." })).toBeVisible();
  await expect(page.getByRole("radio", { name: "Qorongʻi" })).toBeChecked();
  await expect(page.getByRole("radio", { name: "Juda katta" })).toBeChecked();
  expect(await page.evaluate(() => ({
    language: localStorage.getItem("uzcure.lang"),
    theme: localStorage.getItem("uzcure.theme"),
    font: localStorage.getItem("uzcure.fontsize"),
    legacyLanguage: localStorage.getItem("myrehab_lang"),
    legacyTheme: localStorage.getItem("myrehab.theme"),
    legacyFont: localStorage.getItem("myrehab.fontsize"),
  }))).toEqual({ language: "uz", theme: "dark", font: "xlarge", legacyLanguage: null, legacyTheme: null, legacyFont: null });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  expect(errors).toEqual([]);
  expect(failedResponses).toEqual([]);
  const accessibility = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(accessibility.violations).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("doctor-settings.png"), fullPage: true });
});

test("doctor settings remains usable at mobile width and 200% text", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto(`${basePath}/doctor-preview/settings`);
  await page.keyboard.press("Tab");
  await expect(page.locator("[data-skip-link]")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#doctor-settings")).toBeFocused();
  await page.evaluate(() => { document.documentElement.style.fontSize = "200%"; });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  const undersized = await page.locator('a[href],button,select,[data-choice-option]').evaluateAll(elements => elements.flatMap(element => { const box = element.getBoundingClientRect(); return box.width < 44 || box.height < 44 ? [`${element.tagName}:${box.width}x${box.height}`] : []; }));
  expect(undersized).toEqual([]);
});
