import { defineConfig, devices } from "@playwright/test";

import { LIVE_READ, LIVE_READ_SKIP_REASON, browserBarrierArgs, installNodeBarrier } from "./e2e/support/production-barrier";

// Permanent live-verification harness for the UzCure Doctor dashboard mandate.
// Runs ONLY against a real, already-deployed build (PLAYWRIGHT_BASE_URL is
// required to point at https://uzcure.com or a future equivalent staging
// host). It is intentionally separate from playwright.config.ts: that suite
// spins up a local server; this one never does, and it always uses the real
// installed Google Chrome (channel:'chrome'), never the bundled Chromium,
// because the mandate's viewport/DPR/CPU-throttle profiles are meant to
// approximate a real Windows/Chromebook Chrome, not a headless engine quirk.
const liveBaseURL = process.env.PLAYWRIGHT_BASE_URL;
/* This harness signs in to the deployed site (POST /auth/workspace-access), so it
   is a LIVE probe: it loads only for an integrator-named UZCURE_LIVE_READ run,
   and even then the barrier refuses non-GET production requests. */
installNodeBarrier();
if (!LIVE_READ) {
  throw new Error(`playwright.mandate.config.ts: ${LIVE_READ_SKIP_REASON}`);
}
if (!liveBaseURL) {
  throw new Error("playwright.mandate.config.ts requires PLAYWRIGHT_BASE_URL (e.g. https://uzcure.com)");
}

export default defineConfig({
  testDir: "./e2e/mandate",
  outputDir: "./test-results/mandate",
  timeout: 180_000,
  expect: { timeout: 20_000 },
  fullyParallel: false, // pacing is managed explicitly inside the spec (per-locale worker, not per-test)
  // The mandate calls for 4 parallel workers, one per distinct per-language
  // doctor account. Live production's doctor_language mapping returns 503 for
  // every language (see the PRECHECK test) — there is only ONE doctor account
  // available (role:"doctor" with no language param), so all 4 locales share
  // its per-user rate-limit budget. Running them in parallel against a shared
  // account multiplies request pressure and produces 429s that look like
  // product defects but are a harness/account artifact. Until per-language
  // accounts are fixed, this workers value stays 1 (sequential locales) for
  // correctness; raise it back to 4 once distinct accounts exist.
  workers: 1,
  retries: 0,
  reporter: [["list"], ["json", { outputFile: "./test-results/mandate/results.json" }]],
  use: {
    baseURL: liveBaseURL,
    channel: "chrome",
    trace: "off",
    launchOptions: { args: browserBarrierArgs() },
    screenshot: "off", // the spec captures its own named screenshots into the evidence dir
  },
  projects: [
    { name: "mandate-doctor", use: { ...devices["Desktop Chrome"], channel: "chrome" } },
  ],
});
