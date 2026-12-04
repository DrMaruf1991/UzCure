/**
 * Synthetic login-latency monitor.
 *
 * WHY THIS EXISTS
 * On 2026-08-25 a login intermittently took 19.8s (and 28s in a separate run)
 * while App Service reported HttpResponseTime peaking at 194ms. The server
 * never saw the delay, so no server-side metric or alert can catch it. The only
 * place the fault is observable is a real browser driving the real site.
 *
 * This runs the genuine workspace-entry flow in real Google Chrome against the
 * deployed product, records every timing, and — on any run slower than the
 * threshold — dumps the full network waterfall for that run so the next
 * occurrence produces evidence instead of vanishing.
 *
 * Usage:
 *   node scripts/monitor-login-latency.mjs
 *   node scripts/monitor-login-latency.mjs --iterations 40 --threshold-ms 4000
 *   node scripts/monitor-login-latency.mjs --base-url https://uzcure.com --headed
 *
 * Exits non-zero if any run breached the threshold, so a scheduler can treat a
 * breach as a failure. Appends one JSON object per run to the log file, so a
 * long-running series stays analysable.
 */
import { chromium } from "playwright";
import { appendFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const ROLES = [
  "Doctor",
  "General practitioner",
  "Clinic administrator",
  "Patronage nurse",
  "Patient",
  "Caregiver",
  "System administrator",
];

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i !== -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}
const has = (name) => process.argv.includes(`--${name}`);

const BASE = String(arg("base-url", "https://uzcure.com")).replace(/\/+$/, "");
const ITERATIONS = Number(arg("iterations", "12"));
const THRESHOLD = Number(arg("threshold-ms", "4000"));
const LOG = String(arg("out", "monitor-login-latency.jsonl"));
const ONLY_ROLE = arg("role", "");
const NAV_TIMEOUT = 60_000;

const roles = ONLY_ROLE ? [ONLY_ROLE] : ROLES;
const record = (entry) => {
  try {
    mkdirSync(dirname(LOG) === "" ? "." : dirname(LOG), { recursive: true });
    appendFileSync(LOG, `${JSON.stringify(entry)}\n`);
  } catch {
    /* logging must never break the probe */
  }
};

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome", headless: !has("headed") });
const durations = [];
let breaches = 0;

for (let i = 0; i < ITERATIONS; i += 1) {
  const role = roles[i % roles.length];
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const requests = [];
  const failures = [];
  const consoleErrors = [];
  page.on("requestfinished", (request) => {
    try {
      const timing = request.timing();
      requests.push({ url: request.url(), ms: Math.round(timing.responseEnd) });
    } catch {
      /* a request torn down with the context has no timing */
    }
  });
  page.on("response", (response) => {
    if (response.status() >= 400) failures.push(`${response.status()} ${response.url()}`);
  });
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text().slice(0, 200));
  });

  let started = 0;
  let elapsed = -1;
  let landed = "";
  let error = "";
  try {
    await page.goto(`${BASE}/login`, { waitUntil: "networkidle", timeout: NAV_TIMEOUT });
    await page.click('button:has-text("Instant access")');
    await page.waitForTimeout(600);
    requests.length = 0;
    started = Date.now();
    await page.click(`button:has-text("${role}")`);
    await page.waitForURL(/\/dashboard\//, { timeout: NAV_TIMEOUT });
    elapsed = Date.now() - started;
    landed = page.url();
  } catch (caught) {
    elapsed = started ? Date.now() - started : -1;
    landed = page.url();
    error = caught instanceof Error ? caught.message.split("\n")[0] : String(caught);
  }

  const slow = elapsed < 0 || elapsed > THRESHOLD;
  if (slow) breaches += 1;
  if (elapsed >= 0) durations.push(elapsed);

  const waterfall = slow
    ? [...requests].sort((a, b) => b.ms - a.ms).slice(0, 15)
    : undefined;

  record({
    at: new Date().toISOString(),
    role,
    ms: elapsed,
    landed,
    slow,
    thresholdMs: THRESHOLD,
    httpFailures: failures,
    consoleErrors,
    error: error || undefined,
    waterfall,
  });

  const flag = slow ? "SLOW" : "ok  ";
  process.stdout.write(`${flag} ${String(elapsed).padStart(6)}ms  ${role.padEnd(22)} ${landed.replace(BASE, "") || "(no navigation)"}\n`);
  if (slow) {
    if (error) process.stdout.write(`       error: ${error}\n`);
    for (const entry of waterfall ?? []) {
      process.stdout.write(`       ${String(entry.ms).padStart(6)}ms  ${entry.url.slice(0, 96)}\n`);
    }
  }

  await context.close();
}

await browser.close();

durations.sort((a, b) => a - b);
const at = (q) => (durations.length ? durations[Math.min(durations.length - 1, Math.floor(durations.length * q))] : 0);
process.stdout.write(
  `\nruns=${ITERATIONS} ok=${ITERATIONS - breaches} breaches=${breaches} ` +
    `p50=${at(0.5)}ms p90=${at(0.9)}ms max=${durations[durations.length - 1] ?? 0}ms threshold=${THRESHOLD}ms\n` +
    `log: ${LOG}\n`,
);

process.exit(breaches > 0 ? 1 : 0);
