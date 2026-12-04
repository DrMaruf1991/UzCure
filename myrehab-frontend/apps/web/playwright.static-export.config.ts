import { defineConfig, devices } from "@playwright/test";

import { browserBarrierArgs, installNodeBarrier, requireApiBase } from "./e2e/support/production-barrier";

/**
 * Same-document navigation on the desktop rail depends on the shell's Links
 * behaving correctly on the DEPLOYED target — Azure Static Web Apps, a
 * static export (`next build` with `NEXT_DEPLOY_TARGET=static-export`) —
 * not only on the standalone dev-parity server `playwright.config.ts` uses.
 * The standalone server never reproduces SWA's routing (an extensionless
 * `?_rsc=` request answered with the HTML document instead of a 404 or the
 * RSC payload), so a regression here can pass every other gate and still add
 * ~4s to every rail click once deployed (ROOT-TRUTH review, 2026-09-14: the
 * static build failed shell-persistent-chrome.spec.ts 3/12 with `prefetch`
 * left on; 13/13 with `prefetch={false}`).
 *
 * `npm run test:static-export` runs `e2e/shell-persistent-chrome.spec.ts`
 * against a real static-export build served by
 * `scripts/playwright-static-export-server.mjs`, which reproduces exactly
 * that one routing behaviour (see the script's own comment) rather than
 * being a general SWA emulator.
 */
installNodeBarrier();
/* No fallback: this build used to default to the production API. */
const apiBaseURL = requireApiBase();
const port = 3101;

export default defineConfig({
  testDir: "./e2e",
  testMatch: ["shell-persistent-chrome.spec.ts"],
  outputDir: "./test-results/static-export",
  reporter: [["list"], ["html", { outputFolder: "playwright-report/static-export", open: "never" }]],
  use: { baseURL: `http://127.0.0.1:${port}`, screenshot: "only-on-failure", trace: "retain-on-first-failure", launchOptions: { args: browserBarrierArgs() } },
  webServer: {
    command: `node scripts/clean-next-build.mjs && node scripts/stamp-build.mjs && next build --webpack && node scripts/playwright-static-export-server.mjs`,
    url: `http://127.0.0.1:${port}/login`,
    reuseExistingServer: false,
    timeout: 600_000,
    env: { NEXT_DEPLOY_TARGET: "static-export", NEXT_PUBLIC_API_BASE_URL: apiBaseURL, PORT: String(port) },
  },
  projects: [{ name: "google-chrome", use: { ...devices["Desktop Chrome"], channel: "chrome" } }],
});
