/**
 * LIVE staging certification in real Google Chrome - no mocks, no route stubs.
 *
 * Runs against the DEPLOYED staging artifact (PLAYWRIGHT_BASE_URL=https://staging.uzcure.com,
 * NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api). Sessions come only from the
 * credential-free workspace-access endpoint, so no password or token is ever typed or injected.
 * It creates NO generation jobs: the doctor pages open plans that already exist
 * (CERT_DOCTOR_JOBS='{"en":"<job>","ru":"<job>","uz":"<job>","uz-Cyrl":"<job>"}').
 *
 * For every role and language it asserts: the page renders its content, the document language
 * matches, nothing overflows horizontally, no uncaught page error and no 5xx; refresh keeps the
 * state; Back/Forward returns to it; a second tab shows the same revision. Console errors and
 * 4xx responses are recorded per page into test-results/live-cert/*.json and fail the test.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
const LANGS = ["en", "ru", "uz", "uz-Cyrl"] as const;
type Lang = (typeof LANGS)[number];
const DOCTOR_JOBS: Partial<Record<Lang, string>> = JSON.parse(process.env.CERT_DOCTOR_JOBS || "{}");

test.skip(!WEB.includes("staging.uzcure.com") || !API.includes("api-staging.uzcure.com"), "live staging only");
/* Real network, several full page loads per test (refresh, Back/Forward, a second tab). */
test.setTimeout(180_000);

type Observed = { console: string[]; pageErrors: string[]; http4xx: string[]; http5xx: string[] };

function observe(page: Page): Observed {
  const seen: Observed = { console: [], pageErrors: [], http4xx: [], http5xx: [] };
  page.on("console", (message) => {
    if (message.type() === "error") seen.console.push(message.text().slice(0, 300));
  });
  page.on("pageerror", (error) => seen.pageErrors.push(String(error).slice(0, 300)));
  page.on("response", (response) => {
    const url = response.url();
    if (!url.startsWith(API) && !url.startsWith(WEB)) return;
    const line = `${response.status()} ${response.request().method()} ${url.replace(API, "API").replace(WEB, "WEB").split("?")[0]}`;
    if (response.status() >= 500) seen.http5xx.push(line);
    else if (response.status() >= 400) seen.http4xx.push(line);
  });
  return seen;
}

/* Signed in FROM THE PAGE, exactly as the app does it: a same-site fetch from the
   staging origin. Node-side requests are refused by the production barrier (the
   staging host shares an IP with production), and must stay refused. */
async function signIn(context: BrowserContext, body: Record<string, string>) {
  const page = await context.newPage();
  /* A static same-origin document that never navigates: the site root redirects
     client-side after hydration, which cancelled the in-flight sign-in fetch
     under parallel load ("Failed to fetch" while the server logged 200). */
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api, payload }) => {
      const response = await fetch(`${api}/auth/workspace-access`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      return response.status;
    },
    { api: API, payload: body },
  );
  await page.close();
  expect(status, `workspace-access ${JSON.stringify(body)}`).toBe(200);
}

async function useLanguage(context: BrowserContext, lang: Lang) {
  await context.addInitScript((value) => {
    try {
      localStorage.setItem("uzcure.lang", value);
    } catch {
      /* storage unavailable: the app falls back to English and the lang assertion catches it */
    }
  }, lang);
}

async function assertHealthyPage(page: Page, lang: Lang) {
  await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => undefined);
  /* The static page ships lang="en" and the stored language is applied after
     hydration (LocaleBootstrap effect); under CPU load network-idle can precede
     it, so wait for the attribute rather than reading it once. */
  await expect(page.locator("html"), "document language").toHaveAttribute("lang", new RegExp(`^${lang}$`, "i"), { timeout: 20_000 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, "horizontal overflow in CSS px").toBeLessThanOrEqual(1);
  await expect(page.locator("main").first()).toBeVisible();
}

function record(testTitle: string, project: string, seen: Observed) {
  mkdirSync("test-results/live-cert", { recursive: true });
  const name = `${project}__${testTitle}`.replace(/[^a-z0-9_.-]+/gi, "_").slice(0, 150);
  writeFileSync(`test-results/live-cert/${name}.json`, JSON.stringify(seen, null, 1));
}

function expectClean(seen: Observed) {
  expect(seen.pageErrors, "uncaught page errors").toEqual([]);
  expect(seen.http5xx, "5xx responses").toEqual([]);
  expect(seen.http4xx, "4xx responses").toEqual([]);
  expect(seen.console, "console errors").toEqual([]);
}

for (const lang of LANGS) {
  test(`doctor ${lang}: generated plan review renders, survives refresh, back/forward and a second tab`, async ({ browser }, info) => {
    const job = DOCTOR_JOBS[lang];
    test.skip(!job, `no CERT_DOCTOR_JOBS entry for ${lang}`);
    const context = await browser.newContext();
    await useLanguage(context, lang);
    await signIn(context, { role: "doctor" });
    const page = await context.newPage();
    const seen = observe(page);
    const url = `${WEB}/dashboard/composer?job_id=${job}`;
    await page.goto(url);
    const facts = page.locator("[data-plan-facts]");
    await expect(facts).toBeVisible({ timeout: 45_000 });
    await assertHealthyPage(page, lang);
    const heading = (await page.locator("h1").first().innerText()).trim();
    expect(heading.length).toBeGreaterThan(0);

    await page.reload();
    await expect(facts).toBeVisible({ timeout: 45_000 });
    expect((await page.locator("h1").first().innerText()).trim()).toBe(heading);

    await page.goto(`${WEB}/dashboard/today`);
    await assertHealthyPage(page, lang);
    await page.goBack();
    await expect(facts).toBeVisible({ timeout: 45_000 });
    await page.goForward();
    await assertHealthyPage(page, lang);
    await page.goBack();
    await expect(facts).toBeVisible({ timeout: 45_000 });

    const second = await context.newPage();
    const seenSecond = observe(second);
    await second.goto(url);
    await expect(second.locator("[data-plan-facts]")).toBeVisible({ timeout: 45_000 });
    expect((await second.locator("h1").first().innerText()).trim()).toBe(heading);

    const merged: Observed = {
      console: [...seen.console, ...seenSecond.console],
      pageErrors: [...seen.pageErrors, ...seenSecond.pageErrors],
      http4xx: [...seen.http4xx, ...seenSecond.http4xx],
      http5xx: [...seen.http5xx, ...seenSecond.http5xx],
    };
    record(info.title, info.project.name, merged);
    await context.close();
    expectClean(merged);
  });
}

const ROLE_HOME: Array<{ role: string; path: string }> = [
  { role: "patient", path: "/dashboard/patient-today" },
  { role: "patient", path: "/dashboard/patient-plan" },
  { role: "caregiver", path: "/dashboard/caregiver" },
  { role: "gp", path: "/dashboard/gp-today" },
  { role: "nurse", path: "/dashboard/nurse" },
  { role: "clinic_admin", path: "/dashboard/clinic" },
];

for (const lang of LANGS) {
  for (const { role, path } of ROLE_HOME) {
    test(`${role} ${lang}: ${path} renders cleanly and survives a refresh`, async ({ browser }, info) => {
      const context = await browser.newContext();
      await useLanguage(context, lang);
      await signIn(context, { role });
      const page = await context.newPage();
      const seen = observe(page);
      await page.goto(`${WEB}${path}`);
      await assertHealthyPage(page, lang);
      await page.reload();
      await assertHealthyPage(page, lang);
      record(info.title, info.project.name, seen);
      await context.close();
      expectClean(seen);
    });
  }
}
