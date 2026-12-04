import { defineConfig, devices } from "@playwright/test";

import { browserBarrierArgs, installNodeBarrier, requireApiBase } from "./e2e/support/production-barrier";
import { DESKTOP_PROFILES } from "./e2e/viewport-profiles";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const profile = basePath ? "next-pilot" : "root";
const liveBaseURL = process.env.PLAYWRIGHT_BASE_URL;
/* One local server per port: parallel worktrees each set PLAYWRIGHT_PORT. */
const port = process.env.PLAYWRIGHT_PORT ?? "3100";
const baseURL = liveBaseURL ?? `http://127.0.0.1:${port}`;
/* PRODUCTION NETWORK BARRIER (e2e/support/production-barrier.ts). There is no
   API default: a missing NEXT_PUBLIC_API_BASE_URL stops the run here, a
   production API base stops it unless UZCURE_LIVE_READ=1, Node network calls
   to uzcure.com throw in the runner and every worker (this config is loaded in
   both), and Chrome cannot resolve uzcure.com. The old
   PLAYWRIGHT_ALLOW_PRODUCTION switch is gone: it let a local build sign in to
   production, which is exactly what the barrier exists to prevent. */
installNodeBarrier();
const apiBaseURL = requireApiBase();

export default defineConfig({
  // Keep local verification responsive on the shared workstation. CI can
  // retain Playwright's default parallelism; CLI --workers still overrides.
  workers: process.env.CI ? undefined : 1,
  testDir:"./e2e",
  outputDir:`./test-results/${profile}`,
  reporter:[["list"],["html",{ outputFolder:`playwright-report/${profile}`, open:"never" }]],
  use:{ baseURL, screenshot:"only-on-failure", trace:"retain-on-first-failure", launchOptions:{ args: browserBarrierArgs() } },
  // Live production runs assert over a real CDN + API where hydration
  // (html[lang]) and data-dependent headings land in 5-12s under parallel
  // workers; the 5s default expect timeout is provisioned for localhost and
  // produced recurring single-assert flakes (lang=en races, heading
  // visibility). Assertions are unchanged — only their patience is sized to
  // the environment. Local runs keep the strict default.
  expect: liveBaseURL ? { timeout: 15_000 } : undefined,
  webServer: liveBaseURL ? undefined : { command:"npm run build && node scripts/playwright-standalone-server.mjs", url:`http://127.0.0.1:${port}${basePath || "/"}`, reuseExistingServer:false, timeout:600_000, env:{ NEXT_PUBLIC_API_BASE_URL:apiBaseURL, HOSTNAME:"127.0.0.1", PORT:port } },
  projects:[
    { name:"large-desktop", use:{ ...devices["Desktop Chrome"], channel:"chrome", viewport:{ width:1440, height:1000 } } },
    { name:"small-laptop", use:{ ...devices["Desktop Chrome"], channel:"chrome", viewport:{ width:1024, height:820 } } },
    { name:"tablet", use:{ ...devices["Desktop Chrome"], channel:"chrome", viewport:{ width:834, height:1194 }, isMobile:true, hasTouch:true } },
    { name:"mobile-web", use:{ ...devices["Pixel 7"], channel:"chrome" } },
    { name:"mobile-narrow", use:{ ...devices["Pixel 7"], channel:"chrome", viewport:{ width:360, height:780 } } },
    { name:"google-chrome", use:{ ...devices["Desktop Chrome"], channel:"chrome" } },
    { name:"mobile-google-chrome", use:{ ...devices["Pixel 7"], channel:"chrome" } },
    /* The ledger's desktop acceptance profiles (FINAL Section 13, finding F11):
       real Google Chrome at each exact CSS viewport. */
    ...DESKTOP_PROFILES.map((profile) => ({ name: profile.project, use: { ...devices["Desktop Chrome"], channel: "chrome", viewport: { width: profile.width, height: profile.height } } })),
  ],
});
