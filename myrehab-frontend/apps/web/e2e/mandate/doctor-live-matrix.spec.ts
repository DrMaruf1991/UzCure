/**
 * Permanent live-verification harness — UzCure Doctor dashboard mandate.
 *
 * Runs against a live deployed build only (PLAYWRIGHT_BASE_URL). Never runs
 * against localhost/staging mocks. Re-run after every remediation tranche as
 * the regression gate: `npm run test:mandate` (see package.json) or
 *   PLAYWRIGHT_BASE_URL=https://uzcure.com npx playwright test \
 *     --config=playwright.mandate.config.ts e2e/mandate/doctor-live-matrix.spec.ts
 *
 * Scope selection via env (defaults = full mandate matrix):
 *   MANDATE_LOCALES   comma list, subset of en,ru,uz,uz-Cyrl
 *   MANDATE_PAGES     comma list, subset of DOCTOR_PAGES keys
 *   MANDATE_PROFILES  comma list of Profile names from helpers.ts PROFILES
 *   MANDATE_EVIDENCE_DIR  output dir (default D:\UzCureMandate\evidence\before\2026-09-13-p1-before)
 *
 * Every metrics record is one line of JSONL at
 *   <evidence dir>/metrics.jsonl
 * A record whose `rateLimited` flag is true was captured during/after an
 * observed 429 on that page load and MUST be treated as invalid, not as a
 * product signal (see harness_limitations in the run's structured report).
 */
import { expect, test } from "@playwright/test";
import { LIVE_READ, LIVE_READ_SKIP_REASON, LIVE_SITE_PATTERN, guardLiveReadOnly, liveReadSession, liveReadSessionEnvName, liveReadSessionSkipReason, requireApiBase } from "../support/production-barrier";

/* LIVE probe against the deployed site. Production network barrier
   (e2e/support/production-barrier.ts): skipped unless the integrator names this
   run with UZCURE_LIVE_READ=1, and even then every non-GET request to the live
   host is aborted -- including a sign-in POST, which is why this suite may not
   sign itself in. The doctor session is exported once by the integrator and
   named in UZCURE_LIVE_READ_SESSION_DOCTOR, optionally per locale
   (UZCURE_LIVE_READ_SESSION_DOCTOR_UZ_CYRL and friends). */
const doctorSession = (lang?: string) => (LIVE_READ ? liveReadSession("doctor", lang) : undefined);
test.skip(!LIVE_READ, LIVE_READ_SKIP_REASON);
test.skip(LIVE_READ && !doctorSession(), liveReadSessionSkipReason("doctor"));
import AxeBuilder from "@axe-core/playwright";
import fs from "node:fs";
import path from "node:path";
import {
  DOCTOR_PAGES,
  LOCALES,
  MISSING_DOCTOR_ROUTES,
  PROFILES,
  appendJsonl,
  fetchFirstPatientId,
  setLocale,
  sleep,
  waitForMainReady,
} from "./helpers";
import { collectDomMetrics, installClsObserver, readCls } from "./dom-metrics";
import { declaredSelection, declaredShortfall } from "../support/declared-selection";

const apiBase = requireApiBase();
const evidenceDir = process.env.MANDATE_EVIDENCE_DIR ?? "D:\\UzCureMandate\\evidence\\before\\2026-09-13-p1-before";
const metricsFile = path.join(evidenceDir, "metrics.jsonl");
const screenshotDir = path.join(evidenceDir, "screenshots");

/* SELECTION CANNOT NARROW THIS HARNESS IN SILENCE (e2e/support/declared-selection.ts).
   Measured on ade439c2 with `--list`, before this change:
     MANDATE_LOCALES=fr  -> registers a real cell "doctor live matrix - fr", and
                            liveReadSession("doctor","fr") falls back to the generic
                            UZCURE_LIVE_READ_SESSION_DOCTOR, so a locale the product
                            does not support would have produced live measurements
                            under that name, with the PRECHECK still green because it
                            iterates LOCALES, not the selection;
     MANDATE_LOCALES=EN  -> registers a cell named "EN" the same way;
     MANDATE_LOCALES=en  -> 2 tests instead of 5: three locales omitted, nothing skipped,
                            nothing reported;
     MANDATE_PAGES=nonexistent-page / MANDATE_PROFILES=nonexistent-profile
                         -> still 5 tests, each measuring ZERO pages or profiles.
   Now: an unknown value throws here, and any narrowing must be declared in
   MANDATE_PARTIAL ("locales", "pages", "profiles"). This is enforced at registration
   rather than in a test because everything in this file is skipped without
   UZCURE_LIVE_READ, so a gate inside a test would be skipped with it. */
/* A mistyped declaration token is named as itself, before any selection is judged:
   otherwise MANDATE_PARTIAL=locale would be reported as an undeclared narrowing. */
const MANDATE_TOKENS = ["locales", "pages", "profiles"];
const undeclarable = declaredShortfall("MANDATE_PARTIAL").filter((token) => !MANDATE_TOKENS.includes(token));
if (undeclarable.length) throw new Error(`MANDATE_PARTIAL: unknown token(s) ${undeclarable.join(", ")}; allowed ${MANDATE_TOKENS.join(", ")}`);

const wantedLocales = declaredSelection(LOCALES, "MANDATE_LOCALES", "locales", "MANDATE_PARTIAL");
const wantedPageKeys = declaredSelection(DOCTOR_PAGES.map((p) => p.key), "MANDATE_PAGES", "pages", "MANDATE_PARTIAL");
const wantedProfileNames = declaredSelection(PROFILES.map((p) => p.name), "MANDATE_PROFILES", "profiles", "MANDATE_PARTIAL");

const pages = DOCTOR_PAGES.filter((p) => wantedPageKeys.includes(p.key));
const profiles = PROFILES.filter((p) => wantedProfileNames.includes(p.name));
for (const [token, selected, all] of [["locales", wantedLocales.length, LOCALES.length], ["pages", pages.length, DOCTOR_PAGES.length], ["profiles", profiles.length, PROFILES.length]] as const) {
  if (declaredShortfall("MANDATE_PARTIAL").includes(token) && selected === all) {
    throw new Error(`MANDATE_PARTIAL declares "${token}" but this run uses all ${all} of them; the declaration must match what was really omitted.`);
  }
}

const englishStrings: string[] = (() => {
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "src", "locales", "en.json"), "utf8"));
    return Object.values(raw).filter((v): v is string => typeof v === "string" && v.length >= 6);
  } catch {
    return [];
  }
})();

test.beforeAll(() => {
  fs.mkdirSync(evidenceDir, { recursive: true });
  fs.mkdirSync(screenshotDir, { recursive: true });
});

// One mandate-wide record of which per-language doctor sessions the integrator
// supplied, checked once (it is not locale- or page-scoped) rather than per
// test. This replaces the old per-language workspace-access sign-in probe: a
// LIVE-READ run aborts that POST by contract, so the suite reads exported
// read-only sessions instead. Which locales have their own doctor account is
// now visible from which per-locale session files exist.
test("PRECHECK: per-language doctor read-only sessions", () => {
  const results: Record<string, { env: string; supplied: boolean; perLocale: boolean }> = {};
  for (const lang of LOCALES) {
    const perLocaleEnv = liveReadSessionEnvName("doctor", lang);
    const resolved = doctorSession(lang);
    results[lang] = { env: perLocaleEnv, supplied: Boolean(resolved), perLocale: Boolean(process.env[perLocaleEnv]?.trim()) };
    if (resolved) {
      const state = JSON.parse(fs.readFileSync(resolved, "utf8")) as { cookies?: unknown[]; origins?: unknown[] };
      expect(Array.isArray(state.cookies) || Array.isArray(state.origins), `${perLocaleEnv} must name a Playwright storageState file`).toBe(true);
    }
  }
  appendJsonl(path.join(evidenceDir, "precheck-doctor-language-sessions.jsonl"), { ts: new Date().toISOString(), results });
  console.log("doctor_language read-only sessions:", JSON.stringify(results));

  /* COMPLETENESS BEFORE CONTENT. Recording what was collected and asserting
     only over those entries makes a precheck vacuous for whatever was never
     collected: `{}` and a partial `{en: ...}` both satisfy a filter over
     Object.entries (external GPT-6-astra review of 95781a5e, finding 1;
     OPUS-2 929b7605 closed the same window on the sign-in form of this
     precheck, which OPUS-5 da82969f had already replaced with the
     read-only-session form kept above). No reachable path omits a locale
     today - this loop iterates the module-level LOCALES, not the
     env-narrowable `wantedLocales` - so the gap is latent, closed here so
     that narrowing the loop later cannot empty the gate. A locale with no
     resolvable session would otherwise reach the matrix below with
     storageState undefined, i.e. an unauthenticated run reported as a
     doctor run. NOT EXECUTED: this config refuses to load without
     UZCURE_LIVE_READ, which is deliberately not set outside a sanctioned
     read-only probe. */
  expect(LOCALES.length, "the mandate's locale list must be the four supported locales").toBe(4);
  expect(Object.keys(results).sort(), `every locale must have been asked; got ${JSON.stringify(results)}`).toEqual([...LOCALES].sort());
  const unsupplied = Object.entries(results).filter(([, r]) => !r.supplied).map(([lang, r]) => `${lang} (${r.env})`);
  expect(unsupplied, `every locale needs a read-only doctor session before the matrix runs; missing: ${JSON.stringify(unsupplied)}`).toEqual([]);
});

for (const lang of wantedLocales) {
  test(`doctor live matrix — ${lang}`, async ({ browser }) => {
    test.setTimeout(30 * 60_000);
    const isLive = LIVE_SITE_PATTERN.test((() => { try { return new URL(process.env.PLAYWRIGHT_BASE_URL ?? "").hostname; } catch { return ""; } })());
    const ctx = await browser.newContext({ storageState: doctorSession(lang), viewport: { width: 1366, height: 768 } });
    await guardLiveReadOnly(ctx);
    const page = await ctx.newPage();
    /* REGISTERED ONCE. This used to be called inside the per-page loop
       below, and Playwright ACCUMULATES init scripts on a page: after N
       pages, N copies of installClsObserver ran on every navigation, each
       adding the same layout-shift entries to the same window.__mandateCls.
       The reported CLS was therefore the true value multiplied by the
       position of the page in the loop. Measured against a fresh-context
       load of the same route on deployed staging (00ceb1a7):

         page        idx  reported  true      ratio
         composer     3   0.000127  0.000042  3.00
         monitoring   4   0.005615  0.001404  4.00
         inbox        5   0.170911  0.034182  5.00
         audit        8   0.842120  0.105265  8.00

       audit was read as a catastrophic 0.84 when the page actually shifts
       0.105, and inbox as 0.171 when it shifts 0.034, which is inside the
       good band. A number that scales with loop position is not a
       measurement. */
    await page.addInitScript(installClsObserver);

    let rateLimitedThisPage = false;
    const consoleErrors: string[] = [];
    const failedRequests: { url: string; status: number }[] = [];
    const apiRequestUrls: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("response", (res) => {
      const url = res.url();
      if (url.includes("/api/")) apiRequestUrls.push(url.split("?")[0]);
      if (res.status() === 429) rateLimitedThisPage = true;
      if (res.status() >= 400) failedRequests.push({ url, status: res.status() });
    });

    await setLocale(page, lang);

    const patientId = await fetchFirstPatientId(page, apiBase);

    for (const pageDef of pages) {
      if (pageDef.needsPatientId && !patientId) {
        appendJsonl(metricsFile, { locale: lang, page: pageDef.key, error: "no live patient id available", ts: new Date().toISOString() });
        continue;
      }
      const route = pageDef.needsPatientId ? `${pageDef.route}?patient_id=${patientId}` : pageDef.route;

      // Load once at the first profile's viewport; every subsequent profile
      // for this page RESIZES the same loaded page rather than reloading, to
      // stay inside the live per-user rate limit (see live-desktop-fix-matrix.spec.ts).
      let loaded = false;
      for (const profile of profiles) {
        rateLimitedThisPage = false;
        consoleErrors.length = 0;
        failedRequests.length = 0;
        apiRequestUrls.length = 0;

        await ctx.setDefaultTimeout(30_000);
        await page.setViewportSize({ width: profile.width, height: profile.height });
        // deviceScaleFactor cannot change on an existing page/context in
        // Playwright without a new context; approximate the 125%/150% and
        // chromebook profiles' DPR via CDP where the browser is Chromium-based.
        const client = await ctx.newCDPSession(page).catch(() => null);
        if (client) {
          await client.send("Emulation.setDeviceMetricsOverride", {
            width: profile.width,
            height: profile.height,
            deviceScaleFactor: profile.deviceScaleFactor,
            mobile: false,
          }).catch(() => {});
          if (profile.cpuThrottle) {
            await client.send("Emulation.setCPUThrottlingRate", { rate: profile.cpuThrottle }).catch(() => {});
          } else {
            await client.send("Emulation.setCPUThrottlingRate", { rate: 1 }).catch(() => {});
          }
        }

        const navStart = Date.now();
        if (!loaded) {
          await page.goto(route, { waitUntil: "domcontentloaded" });
          loaded = true;
        } else {
          // Re-run the CLS observer install for the resize-only path too, since
          // it was only registered via addInitScript at first navigation.
          await page.evaluate(installClsObserver).catch(() => {});
        }
        await waitForMainReady(page);
        await page.waitForTimeout(2_000); // +2s per mandate CLS window
        const mainReadyMs = Date.now() - navStart;

        if (rateLimitedThisPage) {
          appendJsonl(metricsFile, {
            locale: lang, page: pageDef.key, profile: profile.name, route,
            rateLimited: true, ts: new Date().toISOString(),
            note: "429 observed during this load; record invalid, not a product signal",
          });
          await sleep(15_000);
          if (client) await client.detach().catch(() => {});
          continue;
        }

        const dom = await page.evaluate(collectDomMetrics, englishStrings).catch((e) => ({ error: String(e) }));
        const cls = await page.evaluate(readCls).catch(() => null);

        // Keyboard focus visibility for first 15 tab stops.
        const focusVisibility: { index: number; hasOutline: boolean; tag: string }[] = [];
        await page.keyboard.press("Tab").catch(() => {});
        for (let i = 0; i < 15; i++) {
          const info = await page.evaluate(() => {
            const el = document.activeElement as HTMLElement | null;
            if (!el || el === document.body) return null;
            const style = getComputedStyle(el);
            const hasOutline = style.outlineStyle !== "none" && style.outlineWidth !== "0px";
            const hasVisibleFocusRing = hasOutline || style.boxShadow !== "none";
            return { tag: el.tagName.toLowerCase(), hasOutline: hasVisibleFocusRing };
          }).catch(() => null);
          if (info) focusVisibility.push({ index: i, ...info });
          await page.keyboard.press("Tab").catch(() => {});
        }

        // axe-core — only on the 100% profiles to keep the live-site request
        // budget sane; scaled/chromebook profiles reuse the same DOM/CSS and
        // axe's DOM-structural rules don't vary with DPR.
        let axeSummary: unknown = null;
        if (profile.category === "100pct") {
          try {
            const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
            axeSummary = {
              violations: axe.violations.map((v) => ({ id: v.id, impact: v.impact, nodeCount: v.nodes.length, help: v.help })),
            };
          } catch (e) {
            axeSummary = { error: String(e) };
          }
        }

        const uniqueApiEndpoints = new Set(apiRequestUrls);
        const record = {
          ts: new Date().toISOString(),
          locale: lang,
          page: pageDef.key,
          route,
          profile: profile.name,
          profileCategory: profile.category,
          viewport: { width: profile.width, height: profile.height, dpr: profile.deviceScaleFactor },
          mainReadyMs,
          clsSinceNav: cls,
          consoleErrorCount: consoleErrors.length,
          consoleErrorsSample: consoleErrors.slice(0, 5),
          failedRequestCount: failedRequests.filter((f) => f.status >= 400).length,
          failed403Count: failedRequests.filter((f) => f.status === 403).length,
          failed429Count: failedRequests.filter((f) => f.status === 429).length,
          failedRequestsSample: failedRequests.slice(0, 10),
          apiRequestCount: apiRequestUrls.length,
          apiUniqueEndpointCount: uniqueApiEndpoints.size,
          apiDuplicateCount: apiRequestUrls.length - uniqueApiEndpoints.size,
          focusVisibility,
          axe: axeSummary,
          dom,
          rateLimited: false,
        };
        appendJsonl(metricsFile, record);

        // Screenshots: full-page at 1366x768 and 1920x1080; viewport-only elsewhere.
        const shotName = `${pageDef.key}__${lang}__${profile.name}.png`.replace(/[?&=]/g, "_");
        const fullPage = profile.name === "1366x768@100" || profile.name === "1920x1080@100";
        await page.screenshot({ path: path.join(screenshotDir, shotName), fullPage }).catch(() => {});

        if (client) await client.detach().catch(() => {});
        if (isLive) await sleep(4_000); // pacing between profile resizes on the live per-user limiter
      }
      if (isLive) await sleep(6_000); // pacing between routes
    }

    await ctx.close();
  });
}

test.afterAll(() => {
  appendJsonl(path.join(evidenceDir, "missing-routes.jsonl"), { ts: new Date().toISOString(), missing: MISSING_DOCTOR_ROUTES });
});
