/**
 * LIVE ROOT PROBES: each test reproduces one defect on the deployed staging
 * system, exactly as the web workspace renders it, and fails while the defect
 * is live. Run before a fix (it must fail) and after the fix is deployed (it
 * must pass).
 *
 *   PLAYWRIGHT_BASE_URL=https://staging.uzcure.com \
 *   NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api \
 *   UZCURE_NETWORK_ALLOW=staging.uzcure.com,api-staging.uzcure.com \
 *   npx playwright test e2e/live-root-probes.spec.ts --project=p0-common-1366x768
 *
 * 1. SIDEBAR HANDOVER SHIFT (30 Sep 2026). The icon-rail collapse at
 *    1024-1599px was applied in an effect after the PLAN screen mounted
 *    (sidebar-state.ts useScreenCollapsedSidebar, called from
 *    plan-workspace.tsx), while the composer's input and progress screens kept
 *    the expanded sidebar: the input -> plan handover moved the whole layout
 *    (fixture CLS 0.2423 against a 0.02 limit). The contract: on one composer
 *    route the sidebar is one width on every screen, from the first paint.
 *
 * 2. DUPLICATE UPLOAD CONTROL. The hidden file input carried the same
 *    accessible name as its visible button (composer-attachments.tsx), so the
 *    accessibility tree exposed two "Upload case history" buttons.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const WEB = process.env.PLAYWRIGHT_BASE_URL ?? "";
const API = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

test.skip(!WEB || !API, "live probes run only against a deployed web and API");

async function signIn(context: BrowserContext) {
  const page = await context.newPage();
  await page.goto(`${WEB}/build.json`);
  const status = await page.evaluate(
    async ({ api }) =>
      (await fetch(`${api}/auth/workspace-access`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: "doctor" }),
      })).status,
    { api: API },
  );
  await page.close();
  expect(status, "workspace access").toBe(200);
}

async function latestPlan(page: Page): Promise<{ jobId: string; patientId: number }> {
  await page.goto(`${WEB}/build.json`);
  const rows = await page.evaluate(async ({ api }) => {
    const body = await (await fetch(`${api}/plans/jobs?status=succeeded&limit=20`, { credentials: "include" })).json();
    return (Array.isArray(body) ? body : body.items || body.jobs || body.data || []) as Array<{ job_id: string; patient_id: number }>;
  }, { api: API });
  expect(rows.length, "a generated plan exists on staging").toBeGreaterThan(0);
  return { jobId: rows[0].job_id, patientId: rows[0].patient_id };
}

/** The sidebar's rendered width once the page has settled. */
async function sidebarWidth(page: Page): Promise<number> {
  /* The workspace navigation, named on every build, sits in the sidebar and
     takes its width: the composer's own section index is a second <aside>. */
  const rail = page.getByRole("navigation", { name: "Workspace navigation" });
  await expect(rail).toBeVisible();
  await page.waitForTimeout(1500);
  return Math.round((await rail.boundingBox())!.width);
}

test("the sidebar is one width on the composer's input and plan screens, from the first paint (1366x768)", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  try {
    await signIn(context);
    const page = await context.newPage();
    await page.addInitScript(() => {
      const store = window as unknown as { __sidebarShift: number };
      store.__sidebarShift = 0;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as Array<PerformanceEntry & { value: number; hadRecentInput: boolean }>) {
          if (!entry.hadRecentInput) store.__sidebarShift += entry.value;
        }
      }).observe({ type: "layout-shift", buffered: true });
    });
    const { jobId, patientId } = await latestPlan(page);

    await page.goto(`${WEB}/dashboard/composer?patient_id=${patientId}`);
    await expect(page.locator("#composer-history")).toBeVisible({ timeout: 60_000 });
    const inputWidth = await sidebarWidth(page);

    await page.goto(`${WEB}/dashboard/composer?job_id=${jobId}`);
    await expect(page.getByTestId("plan-workspace")).toBeVisible({ timeout: 60_000 });
    const planWidth = await sidebarWidth(page);
    const planLoadShift = await page.evaluate(() => (window as unknown as { __sidebarShift: number }).__sidebarShift);

    expect(planWidth, `input screen sidebar ${inputWidth}px, plan screen sidebar ${planWidth}px`).toBe(inputWidth);
    expect(planLoadShift, "layout shift while the plan screen loads").toBeLessThan(0.02);
  } finally {
    await context.close();
  }
});

test("the composer exposes exactly one 'Upload case history' button", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  try {
    await signIn(context);
    const page = await context.newPage();
    const { patientId } = await latestPlan(page);
    await page.goto(`${WEB}/dashboard/composer?patient_id=${patientId}`);
    await expect(page.locator("#composer-history")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole("button", { name: "Upload case history", exact: true })).toHaveCount(1);
  } finally {
    await context.close();
  }
});
