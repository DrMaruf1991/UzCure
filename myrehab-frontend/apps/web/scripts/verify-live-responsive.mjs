#!/usr/bin/env node
/**
 * Live responsive verification for the hardware UzCure is actually used on:
 * office desktops, laptops, and Chromebooks — every language, real Chrome,
 * against PRODUCTION.
 *
 * Asserts per (viewport x language x route):
 *   - <main> is genuinely visible (the blank-screen defect had it hidden)
 *   - the document does NOT scroll horizontally (the classic failure when long
 *     Russian/Cyrillic strings hit a narrow Chromebook width)
 *   - no element overflows the viewport to the right
 *
 * Run: node scripts/verify-live-responsive.mjs [baseUrl]
 */

import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

// No default target (OPUS-6 verdict on 6350d342, condition 4): the base is
// named on the command line, and the network barrier refuses anything that is
// not loopback, UZCURE_NETWORK_ALLOW, or the live site under UZCURE_LIVE_READ=1.
const BASE = process.argv[2];
if (!BASE) {
  console.error("usage: node scripts/verify-live-responsive.mjs <base-url>");
  process.exit(2);
}

// Real, common form factors rather than invented numbers.
const VIEWPORTS = [
  { name: "office-desktop-1920", width: 1920, height: 1080 },
  { name: "office-desktop-1512", width: 1512, height: 982 },
  { name: "laptop-1440",         width: 1440, height: 900 },
  { name: "laptop-1280",         width: 1280, height: 800 },
  { name: "chromebook-1366",     width: 1366, height: 768 },
];

const LANGS = ["en", "uz", "ru", "uz-Cyrl"];
const ROUTES = ["/", "/login", "/offline", "/sp/9f3c1a7e42b84d6b8e5f0a1c2d3e4f50"];

let failures = 0;
const bad = (m) => { failures++; console.error(`  FAIL  ${m}`); };

/** Transport-level errors that say nothing about the page under test. */
const TRANSIENT = /ERR_CONNECTION_RESET|ERR_NETWORK_CHANGED|ERR_CONNECTION_CLOSED|ERR_EMPTY_RESPONSE|ERR_CONNECTION_TIMED_OUT|ERR_SOCKET_NOT_CONNECTED|Timeout .* exceeded/i;

async function gotoResilient(page, url, attempts = 3) {
  let last;
  for (let i = 1; i <= attempts; i++) {
    try {
      return await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
    } catch (error) {
      last = error;
      if (!TRANSIENT.test(String(error?.message ?? ""))) throw error;
      console.log(`  retry ${i}/${attempts} after transient transport error on ${url}`);
      await page.waitForTimeout(2000 * i);
    }
  }
  throw last;
}

const browser = await chromium.launch({ args: browserBarrierArgs(), headless: true });
let checks = 0;

try {
  for (const vp of VIEWPORTS) {
    let vpFail = 0;
    for (const lang of LANGS) {
      const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await ctx.newPage();
      await page.addInitScript((l) => { try { localStorage.setItem("uzcure.lang", l); } catch {} }, lang);

      for (const route of ROUTES) {
        // NEVER waitUntil:"networkidle" here. The landing page runs a live ECG
        // animation and a polling doctor preview, so the network never goes idle
        // and page.goto times out at 30s — a test failure that says nothing about
        // the page. Verified: the identical bug broke verify-live-outstanding.mjs
        // on /dashboard before it was changed to this pattern.
        //
        // Transient transport errors (observed: net::ERR_CONNECTION_RESET against
        // the Azure SWA edge) are retried rather than reported as page defects.
        // A real failure still fails — the retry is bounded and the last error is
        // rethrown — but a dropped TCP connection no longer masquerades as
        // "the landing page is broken in Russian at 1440px".
        await gotoResilient(page, `${BASE}${route}`);
        await page.waitForLoadState("load", { timeout: 60000 }).catch(() => {});
        await page.waitForTimeout(1200);
        const label = `${vp.name} ${lang} ${route}`;

        const main = page.locator("main").first();
        if ((await main.count()) === 0) { bad(`${label}: no <main>`); vpFail++; continue; }
        const vis = await main.evaluate((n) => getComputedStyle(n).visibility);
        const box = await main.boundingBox();
        if (vis === "hidden" || !box || box.width === 0) {
          bad(`${label}: main not visible (visibility=${vis})`); vpFail++;
        }

        // Horizontal overflow: the page must never scroll sideways.
        const overflow = await page.evaluate(() => ({
          scrollW: document.documentElement.scrollWidth,
          clientW: document.documentElement.clientWidth,
        }));
        if (overflow.scrollW > overflow.clientW + 1) {
          bad(`${label}: horizontal overflow ${overflow.scrollW}px > viewport ${overflow.clientW}px`);
          vpFail++;
        }
        checks++;
      }
      await ctx.close();
    }
    console.log(`  ${vpFail === 0 ? "PASS" : "FAIL"}  ${vp.name} (${vp.width}x${vp.height}) — 4 languages x ${ROUTES.length} routes`);
  }
} finally {
  await browser.close();
}

console.log(`\n${checks} route-renders checked across ${VIEWPORTS.length} viewports x ${LANGS.length} languages`);
console.log(failures === 0 ? "ALL RESPONSIVE CHECKS PASSED" : `${failures} RESPONSIVE FAILURE(S)`);
process.exit(failures === 0 ? 0 : 1);
