/**
 * LANG-004 / DS-001: every glyph of the product's text is painted by the
 * product's own web fonts, in all four languages — never by a font that happens
 * to be installed on the reader's machine.
 *
 * Reproduced 2026-09-17 (4424f7d4, Chrome, Windows): public landing and sign-in
 * headings in Russian and Uzbek Cyrillic were painted in the local Times New
 * Roman (Newsreader has no Cyrillic), Uzbek Latin headings mixed in Times for
 * the Uzbek letters, and Uzbek Cyrillic body text fell back to local Arial for
 * letters such as ғ/ў/қ/ҳ. On a machine without those fonts the result differs
 * again; on every machine it is a different typeface mid-word.
 *
 * Oracle: Chrome DevTools CSS.getPlatformFontsForNode, which reports for each
 * element the fonts that actually painted its glyphs and whether each is a web
 * font (isCustomFont). Every sampled element must be painted only by web fonts.
 */
import { expect, test, type CDPSession, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const LOCALES = ["en", "ru", "uz", "uz-Cyrl"] as const;
const PUBLIC_SELECTORS = ["h1", "h2", "h3", "p", "label", "button", "a"];
const WORKSPACE_SELECTORS = ["#uz-route-title", ".uz-eyebrow", "aside nav a span", "[data-workspace-content] h2", "[data-workspace-content] p", "header button"];

async function localGlyphs(page: Page, cdp: CDPSession, selectors: string[]) {
  const { root } = await cdp.send("DOM.getDocument", { depth: -1 });
  const offenders: string[] = [];
  let sampled = 0;
  for (const selector of selectors) {
    const { nodeIds } = await cdp.send("DOM.querySelectorAll", { nodeId: root.nodeId, selector });
    for (const nodeId of nodeIds.slice(0, 12)) {
      const { fonts } = await cdp.send("CSS.getPlatformFontsForNode", { nodeId });
      if (!fonts.length) continue;
      sampled += 1;
      const local = fonts.filter((f) => !f.isCustomFont);
      if (local.length) {
        const { outerHTML } = await cdp.send("DOM.getOuterHTML", { nodeId });
        const text = outerHTML.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 50);
        offenders.push(`${selector} "${text}": ${local.map((f) => `${f.familyName} x${f.glyphCount}`).join(", ")}`);
      }
    }
  }
  expect(sampled, `sampled text elements for ${selectors.join(",")}`).toBeGreaterThan(3);
  return offenders;
}

async function settleFonts(page: Page) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

for (const lang of LOCALES) {
  test(`public landing and sign-in are painted only by web fonts (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto("/login");
    await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("DOM.enable");
    await cdp.send("CSS.enable");
    const offenders: string[] = [];
    for (const path of ["/", "/login"]) {
      await page.goto(path, { waitUntil: "networkidle" });
      await expect(page.locator("html")).toHaveAttribute("lang", lang === "uz-Cyrl" ? /^uz/ : lang);
      await settleFonts(page);
      offenders.push(...(await localGlyphs(page, cdp, PUBLIC_SELECTORS)).map((o) => `${path} ${o}`));
    }
    expect(offenders, `glyphs painted by local fonts in ${lang}`).toEqual([]);
  });

  test(`workspace shell and page are painted only by web fonts (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto("/login");
    await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
    const status = await page.evaluate(
      async (base) => (await fetch(`${base}/auth/workspace-access`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "nurse" }) })).status,
      apiBase,
    );
    expect(status).toBe(200);
    await page.goto("/dashboard/nurse", { waitUntil: "networkidle" });
    await expect(page.locator("[data-workspace-content]")).toBeAttached();
    await settleFonts(page);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("DOM.enable");
    await cdp.send("CSS.enable");
    expect(await localGlyphs(page, cdp, WORKSPACE_SELECTORS), `glyphs painted by local fonts in ${lang}`).toEqual([]);
  });
}

/* Cost control for the fallback change in layout.tsx (adjustFontFallback off
   for Newsreader and Manrope): the web-font swap must not move the public page.
   0.1 is the "good" Cumulative Layout Shift boundary. */
for (const lang of ["en", "ru"] as const) {
  test(`public landing does not shift when its fonts arrive (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto("/login");
    await page.evaluate((l) => localStorage.setItem("uzcure.lang", l), lang);
    await page.addInitScript(() => {
      (window as unknown as { __cls: number }).__cls = 0;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as unknown as { hadRecentInput: boolean; value: number }[]) {
          if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
        }
      }).observe({ type: "layout-shift", buffered: true });
    });
    await page.goto("/", { waitUntil: "networkidle" });
    await settleFonts(page);
    await page.waitForTimeout(500);
    const cls = await page.evaluate(() => (window as unknown as { __cls: number }).__cls);
    test.info().annotations.push({ type: "cls", description: `${lang} ${cls.toFixed(4)}` });
    console.log(`CLS ${lang} ${cls.toFixed(4)}`);
    expect(cls).toBeLessThan(0.1);
  });
}
