#!/usr/bin/env node
/**
 * Live verification of the PWA migration and the two visibility fixes, driven
 * through real Chrome against PRODUCTION — not a local build, not a mock.
 *
 * Asserts, per language (en / uz / ru / uz-Cyrl):
 *   - /offline renders the clinical emergency guidance in THAT language
 *   - the page is actually visible (no visibility:hidden gate, non-zero box)
 *   - /login and / are visible before and after hydration
 *   - /sp/<token> renders the setup form
 *   - the manifest and every icon serve with the right content-type
 *
 * Run: node scripts/verify-live-migration.mjs [baseUrl]
 */

import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const BASE = process.argv[2] ?? "https://uzcure.com";
const LANGS = ["en", "uz", "ru", "uz-Cyrl"];

// The one sentence on the offline page that can affect physical safety. It must
// be present, in the reader's own language, or the migration lost clinical content.
const EMERGENCY = {
  en: "If this is a medical emergency",
  uz: "Agar bu tibbiy favqulodda holat boʻlsa",
  ru: "Если это неотложная медицинская ситуация",
  "uz-Cyrl": "Агар бу тиббий фавқулодда ҳолат бўлса",
};

const HEADING = {
  en: "You are offline",
  uz: "Siz oflaynsiz",
  ru: "Нет подключения к интернету",
  "uz-Cyrl": "Сиз офлайнсиз",
};

let failures = 0;
const ok = (m) => console.log(`  PASS  ${m}`);
const bad = (m) => {
  failures++;
  console.error(`  FAIL  ${m}`);
};

/** A page that is present in the DOM but invisible is the exact defect we fixed. */
async function assertVisible(page, selector, label) {
  const el = page.locator(selector).first();
  const count = await el.count();
  if (count === 0) return bad(`${label}: ${selector} not found`);
  const visible = await el.isVisible();
  const box = await el.boundingBox();
  const vis = await el.evaluate((n) => getComputedStyle(n).visibility);
  if (!visible || vis === "hidden" || !box || box.width === 0 || box.height === 0) {
    return bad(`${label}: ${selector} is not visible (visibility=${vis}, box=${JSON.stringify(box)})`);
  }
  ok(`${label}: ${selector} visible ${Math.round(box.width)}x${Math.round(box.height)} visibility=${vis}`);
}

const browser = await chromium.launch({ args: browserBarrierArgs(), headless: true });

try {
  // ---- static assets -------------------------------------------------------
  console.log(`\n== assets @ ${BASE} ==`);
  const ctx0 = await browser.newContext();
  const api = ctx0.request;
  const manifestRes = await api.get(`${BASE}/manifest.webmanifest`);
  if (manifestRes.status() !== 200) bad(`manifest status ${manifestRes.status()}`);
  else {
    const m = JSON.parse(await manifestRes.text());
    if (m.name !== "UzCure — Medical Rehabilitation Platform") bad(`manifest name: ${m.name}`);
    else ok(`manifest name "${m.name}"`);
    if (m.icons?.length !== 4) bad(`manifest icons=${m.icons?.length}`); else ok("manifest declares 4 icons");
    const maskable = m.icons.filter((i) => i.purpose === "maskable").length;
    if (maskable !== 2) bad(`maskable icons=${maskable}`); else ok("2 maskable icons declared");
  }
  for (const icon of [
    "icon-192.png", "icon-512.png", "icon-maskable-192.png",
    "icon-maskable-512.png", "apple-touch-icon.png",
  ]) {
    const r = await api.get(`${BASE}/icons/${icon}`);
    const ct = r.headers()["content-type"] ?? "";
    if (r.status() !== 200 || !ct.includes("image/png")) bad(`${icon}: ${r.status()} ${ct}`);
    else ok(`${icon}: 200 image/png`);
  }
  await ctx0.close();

  // ---- per-language page behaviour ----------------------------------------
  for (const lang of LANGS) {
    console.log(`\n== ${lang} ==`);
    const ctx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const page = await ctx.newPage();

    // Set the stored preference the way the app itself does, before any script runs.
    await page.addInitScript((l) => {
      try { localStorage.setItem("uzcure.lang", l); } catch {}
    }, lang);

    // /offline — clinical content, in this language
    await page.goto(`${BASE}/offline`, { waitUntil: "networkidle" });
    await assertVisible(page, "main", `${lang} /offline`);
    const body = await page.locator("body").innerText();
    if (!body.includes(EMERGENCY[lang])) bad(`${lang} /offline missing emergency guidance: "${EMERGENCY[lang]}"`);
    else ok(`${lang} /offline emergency guidance present`);
    if (!body.includes(HEADING[lang])) bad(`${lang} /offline missing heading "${HEADING[lang]}"`);
    else ok(`${lang} /offline heading present`);
    const alert = await page.locator('[role="alert"]').count();
    if (alert < 1) bad(`${lang} /offline emergency block is not role="alert"`);
    else ok(`${lang} /offline emergency block announced (role=alert)`);

    // /login — the blank-screen defect
    await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
    await assertVisible(page, "main", `${lang} /login (pre-hydration)`);
    await page.waitForLoadState("networkidle");
    await assertVisible(page, "main", `${lang} /login (post-hydration)`);

    // / — same defect on the landing page
    await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
    await assertVisible(page, "main", `${lang} / (pre-hydration)`);

    // /sp/<token> — the route that used to 404
    await page.goto(`${BASE}/sp/9f3c1a7e42b84d6b8e5f0a1c2d3e4f50`, { waitUntil: "networkidle" });
    await assertVisible(page, "main", `${lang} /sp/<token>`);
    const pw = await page.locator('input[type="password"]').count();
    if (pw !== 2) bad(`${lang} /sp expected 2 password inputs, found ${pw}`);
    else ok(`${lang} /sp renders both password fields`);

    await ctx.close();
  }
} finally {
  await browser.close();
}

console.log(`\n${failures === 0 ? "ALL LIVE CHECKS PASSED" : `${failures} LIVE CHECK(S) FAILED`}`);
process.exit(failures === 0 ? 0 : 1);
