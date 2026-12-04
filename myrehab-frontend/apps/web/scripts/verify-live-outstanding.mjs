#!/usr/bin/env node
/**
 * Live Chrome verification of the OUTSTANDING items I had only checked via
 * scripts, curl, az and git — never in a browser.
 *
 * Each claim is either confirmed against the running system or reported as
 * NOT VERIFIABLE here. Nothing is asserted from configuration alone.
 *
 *   A. PWA is not active            -> navigator.serviceWorker registrations
 *   B. build id is not injected     -> the web surface's own /api/health
 *   C. missing translation keys     -> do uz/ru/uz-Cyrl readers actually see
 *                                      English fallback text on a real page?
 *
 * Run: node scripts/verify-live-outstanding.mjs [baseUrl]
 */

import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const BASE = process.argv[2] ?? "https://uzcure.com";
const LANGS = ["uz", "ru", "uz-Cyrl"];

const browser = await chromium.launch({ args: browserBarrierArgs(), headless: true });
const out = [];
const say = (verdict, msg) => { out.push(`  ${verdict}  ${msg}`); console.log(`  ${verdict}  ${msg}`); };

try {
  // ---- A. is a service worker actually registered? ------------------------
  console.log("\n== A. PWA activation (claim: NOT active) ==");
  {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2500); // give any registration a chance to run
    const sw = await page.evaluate(async () => {
      if (!("serviceWorker" in navigator)) return { supported: false, count: -1 };
      const regs = await navigator.serviceWorker.getRegistrations();
      return { supported: true, count: regs.length, scopes: regs.map((r) => r.scope) };
    });
    if (!sw.supported) say("SKIP", "serviceWorker API unavailable in this context");
    else if (sw.count === 0) say("CONFIRMED", "no service worker registered (PWA genuinely inactive in Chrome)");
    else say("REFUTED", `a service worker IS registered: ${JSON.stringify(sw.scopes)}`);

    const manifestHref = await page.evaluate(() => {
      const l = document.querySelector('link[rel="manifest"]');
      return l ? l.getAttribute("href") : null;
    });
    if (manifestHref) say("INFO", `page links a manifest: ${manifestHref}`);
    else say("INFO", "page does not link a manifest (icons/manifest served but not referenced from <head>)");
    await ctx.close();
  }

  // ---- B. build identifier ------------------------------------------------
  console.log("\n== B. frontend build id (claim: 'local-development') ==");
  {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
    const health = await page.evaluate(async () => {
      const r = await fetch("/api/health", { cache: "no-store" });
      return { status: r.status, body: await r.text() };
    });
    say("INFO", `GET /api/health -> ${health.status} ${health.body.slice(0, 200)}`);
    // Asserts the FIXED behaviour: a real 40-char commit, not the old
    // "local-development" placeholder and not the "unstamped" fallback.
    let parsed = null;
    try { parsed = JSON.parse(health.body); } catch { /* reported below */ }
    const sha = parsed?.build ?? "";
    if (/^[0-9a-f]{40}$/.test(sha)) {
      say("CONFIRMED", `production reports a real build commit ${sha.slice(0, 7)} (target=${parsed.target}, dirty=${parsed.build_dirty})`);
      if (parsed.build_dirty === true) {
        say("WARN", "the deployed bundle was built on top of uncommitted edits (build_dirty=true)");
      }
    } else {
      say("FAIL", `build identity is not a commit: ${JSON.stringify(sha)}`);
    }
    await ctx.close();
  }

  // ---- C. do missing translation keys reach real readers? -----------------
  console.log("\n== C. missing translation keys (claim: readers see English fallbacks) ==");
  {
    // These keys were reported missing from ALL FOUR locales by
    // check-translation-keys-exist. If the fallback is English, a uz/ru reader
    // sees these exact English words on a localized page.
    const ENGLISH_FALLBACKS = ["Refresh", "Approve", "Reject"];
    for (const lang of LANGS) {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      await page.addInitScript((l) => { try { localStorage.setItem("uzcure.lang", l); } catch {} }, lang);
      // /dashboard is reachable without auth (it 200s); the gates render their
      // own states. That is enough to observe fallback behaviour.
      // networkidle never settles on /dashboard: the workspace polls. Using
      // domcontentloaded + an explicit settle is the correct wait for a polling page.
      await page.goto(`${BASE}/dashboard`, { waitUntil: "domcontentloaded", timeout: 60000 });
      await page.waitForTimeout(4000);
      const text = await page.locator("body").innerText();
      const found = ENGLISH_FALLBACKS.filter((w) => new RegExp(`\\b${w}\\b`).test(text));
      if (found.length) say("CONFIRMED", `${lang} /dashboard shows untranslated English: ${found.join(", ")}`);
      else say("NOT-OBSERVED", `${lang} /dashboard: none of ${ENGLISH_FALLBACKS.join("/")} rendered on this route (keys live on authenticated routes not reachable here)`);
      await ctx.close();
    }
  }
} finally {
  await browser.close();
}

console.log("\n--- summary ---");
console.log(out.join("\n"));
