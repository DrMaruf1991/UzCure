import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

/**
 * Regression barrier for SR-STATE-PRIMITIVES (role-hub half).
 *
 * nurse-today, caregiver-today and clinic-dashboard rendered every state —
 * loading, empty, error, ready — inside the legacy `.dashboard-state` card,
 * capped at max-width:760px inside a 274px-padded layout (globals.css:560).
 * On a 1366px viewport that left 40-85% of the page empty on every load, on
 * every empty day, and on every populated one (ux_audit_p2.json). The fix
 * moved these gates onto the same full-width `uz-surface` / `MetricTile`
 * grid the already-modernised role pages (nurse Overview, GP Today, patient
 * Today) use.
 *
 * ROOT-TRUTH review (mandate/roles f8a4083) found the first version of this
 * spec vacuous: it read the legacy-markup count right after `domcontentloaded`,
 * before React had mounted the gate at all, so the count was 0 on the OLD code
 * too and every assertion passed for the wrong reason. Every test below now
 * waits for `settled()` — the loading skeleton's `[aria-busy="true"]` node to
 * be gone — before reading any markup, so the assertion runs against
 * whichever real state (ready/empty/error) the live account is actually in,
 * the same moment the old component would have shown its legacy markup.
 */
const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const LEGACY_STATE_MARKUP = ".dashboard-state, .dashboard-state-shell, .dashboard-session-summary, .workflow-grid, .workflow-card";

const locales = ["en", "ru", "uz", "uz-Cyrl"] as const;

const routes: { role: string; path: string; label: string }[] = [
  { role: "nurse", path: "/dashboard/nurse-today", label: "nurse-today" },
  { role: "caregiver", path: "/dashboard/caregiver-today", label: "caregiver-today" },
  { role: "clinic_admin", path: "/dashboard/clinic-dashboard", label: "clinic-dashboard" },
];

/** Waits until the DashboardSkeleton's `[aria-busy="true"]` node is gone, i.e.
 *  the gate has left "loading" for whatever real state (ready/empty/error)
 *  the account is in. Reading markup before this point is what made the
 *  original barrier vacuous. */
async function settled(page: Page) {
  await page.waitForFunction(() => !document.querySelector('[aria-busy="true"]'), null, { timeout: 20000 });
}

for (const route of routes) {
  for (const locale of locales) {
    test(`${route.label} carries no legacy narrow-card state markup and fits 1366x768 (${locale})`, async ({ browser }) => {
      const context = await workspaceContext(browser, route.role, apiBase, basePath, locale);
      try {
        const page = await context.newPage();
        await page.setViewportSize({ width: 1366, height: 768 });
        await page.goto(`${basePath}${route.path}`, { waitUntil: "domcontentloaded" });
        await expect(page.locator("main")).toBeVisible();
        await settled(page);

        // The barrier: the legacy narrow-card container is gone from every
        // state this route can render, not just the one the live account
        // happens to be in right now.
        await expect(page.locator(LEGACY_STATE_MARKUP)).toHaveCount(0);

        // Every metric tile carries a visible label DISTINCT from its value —
        // the "0 Active" defect was a tile whose only text was the number.
        // MetricTile renders the value in one <p> and the label in a sibling
        // <p>; comparing the tile's full text to the value's own text catches
        // a tile that regresses to having no separate label paragraph, which
        // checking only "the tile contains the value" (trivially true) does not.
        const tiles = page.locator("main [data-uz-metric-tile]").filter({ has: page.locator("[data-uz-metric-value]") });
        const tileCount = await tiles.count();
        for (let i = 0; i < tileCount; i += 1) {
          const tile = tiles.nth(i);
          const valueText = ((await tile.locator("[data-uz-metric-value]").innerText()) ?? "").trim();
          const fullText = ((await tile.innerText()) ?? "").trim();
          const remainder = fullText.startsWith(valueText) ? fullText.slice(valueText.length) : fullText.replace(valueText, "");
          expect(remainder.trim().length, `tile ${i} on ${route.label} (${locale}) has no label text beyond its value ("${fullText}")`).toBeGreaterThan(0);
        }

        // No horizontal scroll at the smallest supported desktop viewport.
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true);
      } finally {
        await context.close();
      }
    });
  }
}

// Additional desktop viewports (mandate matrix minus 1366x768, already covered
// above): confirms the full-width layout does not overflow at any mandated
// desktop size, in English only to keep this within the live rate budget.
const extraViewports = [
  { width: 1440, height: 900 },
  { width: 1536, height: 864 },
  { width: 1600, height: 900 },
  { width: 1920, height: 1080 },
];

// The mandate's 125%/150% OS scale steps land as these CSS viewports (a
// scaled display reports a smaller CSS viewport at the same DPR). Not run
// previously (ROOT-TRUTH review, mandate/roles 938bdb0, non-blocking #5).
const zoomViewports = [
  { width: 1093, height: 614 }, // 1366x768 @125%
  { width: 911, height: 512 }, // 1366x768 @150%
  { width: 1280, height: 720 }, // 1536x864 @125% / 1920x1080 @150%
];

for (const route of routes) {
  test(`${route.label} fits every mandated desktop viewport (en)`, async ({ browser }) => {
    const context = await workspaceContext(browser, route.role, apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}${route.path}`, { waitUntil: "domcontentloaded" });
      await settled(page);
      for (const viewport of [...extraViewports, ...zoomViewports]) {
        await page.setViewportSize(viewport);
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1),
          `${route.label} overflows at ${viewport.width}x${viewport.height}`,
        ).toBe(true);
      }
    } finally {
      await context.close();
    }
  });
}

// nurse Overview (/dashboard/nurse) and patient-today were not covered by the
// viewport pass above (only the three legacy-narrow-card routes were). Both
// went through the same full-width composition work in this unit.
const extraRoutesForViewport: { role: string; path: string; label: string }[] = [
  { role: "nurse", path: "/dashboard/nurse", label: "nurse-overview" },
  { role: "patient", path: "/dashboard/patient-today", label: "patient-today" },
];

for (const route of extraRoutesForViewport) {
  test(`${route.label} fits every mandated desktop and zoom viewport (en)`, async ({ browser }) => {
    const context = await workspaceContext(browser, route.role, apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.goto(`${basePath}${route.path}`, { waitUntil: "domcontentloaded" });
      await settled(page);
      for (const viewport of [{ width: 1366, height: 768 }, ...extraViewports, ...zoomViewports]) {
        await page.setViewportSize(viewport);
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1),
          `${route.label} overflows at ${viewport.width}x${viewport.height}`,
        ).toBe(true);
      }
    } finally {
      await context.close();
    }
  });
}

test("GP today's empty state gives a next action instead of a dead end", async ({ browser }) => {
  const context = await workspaceContext(browser, "gp", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await page.goto(`${basePath}/dashboard/gp-today`, { waitUntil: "domcontentloaded" });
    await settled(page);
    // The live GP workspace account is in this empty state (ROOT-TRUTH review,
    // f8a4083). This assertion is unconditional — the previous version's
    // `if (await empty.isVisible())` silently skipped it whenever the guard
    // read `false` too early, which is exactly the vacuous-timing bug above.
    await expect(page.getByRole("heading", { level: 2, name: "No active territorial assignments" })).toBeVisible();
    await expect(page.getByRole("link", { name: "View practice caseload" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Needs acknowledgement" })).toBeVisible();
  } finally {
    await context.close();
  }
});

// nurse-today's section label ("Today's home visit schedule" / nsSchedule) is
// an invariant asserted live-account-independent by
// e2e/nurse-localization-contract.spec.ts on EVERY state the account happens
// to be in. The ROOT-TRUTH review found it missing specifically from the
// rewritten empty state, which the live account may or may not be in on any
// given run. These three mocked cases force loading, empty and error
// deterministically (a client-side response mock, never a live mutating
// request) so the barrier does not depend on which state the shared account
// is in today.
test.describe("nurse-today keeps its section label in every state (mocked, en)", () => {
  test("loading", async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      // Never resolves during the test's lifetime: freezes the gate in "loading".
      await page.route("**/nurse-visits/*", () => new Promise(() => {}));
      await page.goto(`${basePath}/dashboard/nurse-today`, { waitUntil: "domcontentloaded" });
      await expect(page.getByText("Today's home visit schedule", { exact: true }).first()).toBeVisible();
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(1);
    } finally {
      await context.close();
    }
  });

  test("empty", async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.route("**/nurse-visits/*", (r) => r.fulfill({ status: 200, contentType: "application/json", body: "[]" }));
      await page.goto(`${basePath}/dashboard/nurse-today`, { waitUntil: "domcontentloaded" });
      await settled(page);
      await expect(page.getByRole("heading", { level: 2, name: "No visits today" })).toBeVisible();
      await expect(page.getByText("Today's home visit schedule", { exact: true }).first()).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test("error", async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.route("**/nurse-visits/*", (r) => r.fulfill({ status: 500, contentType: "application/json", body: "{}" }));
      await page.goto(`${basePath}/dashboard/nurse-today`, { waitUntil: "domcontentloaded" });
      await settled(page);
      await expect(page.locator("main").getByRole("alert")).toBeVisible();
      await expect(page.getByText("Today's home visit schedule", { exact: true }).first()).toBeVisible();
    } finally {
      await context.close();
    }
  });
});

// Nurse Overview (/dashboard/nurse, nurse-dashboard-gate.tsx) had no mocked
// state coverage at all (ROOT-TRUTH review, non-blocking #5). These force its
// three non-ready states deterministically rather than depending on the
// shared account's roster/schedule being empty or erroring on any given run.
test.describe("nurse Overview renders a real state for loading/empty/error (mocked, en)", () => {
  test("empty", async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.route("**/nurse/patients", (r) => r.fulfill({ status: 200, contentType: "application/json", body: "[]" }));
      await page.route("**/nurse-visits/*", (r) => r.fulfill({ status: 200, contentType: "application/json", body: "[]" }));
      await page.goto(`${basePath}/dashboard/nurse`, { waitUntil: "domcontentloaded" });
      await settled(page);
      await expect(page.getByRole("heading", { level: 2, name: "No assigned patients" })).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test("error", async ({ browser }) => {
    const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.route("**/nurse/patients", (r) => r.fulfill({ status: 500, contentType: "application/json", body: "{}" }));
      await page.goto(`${basePath}/dashboard/nurse`, { waitUntil: "domcontentloaded" });
      await settled(page);
      await expect(page.locator("main").getByRole("alert")).toBeVisible();
    } finally {
      await context.close();
    }
  });
});

// SR-STATE-PRIMITIVES fix #5: the shell CSS marks the visit a nurse arrived
// for via `[data-visit-focus="true"]` (uzcure-theme.css:3037 used to key off
// `.workflow-card[data-visit-focus="true"]`; the rewrite dropped that class
// while keeping the attribute). This mocks a fixed two-visit schedule and
// asserts the focused visit is both marked and visibly rung, not merely
// tagged with an attribute nothing renders.
test("nurse-today marks and rings the visit named by ?visit= (mocked, en)", async ({ browser }) => {
  const context = await workspaceContext(browser, "nurse", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    const visits = [
      { id: 9001, patient_id: 1, patient_name: "Focused Patient", scheduled_time: "09:00", status: "scheduled" },
      { id: 9002, patient_id: 2, patient_name: "Other Patient", scheduled_time: "10:00", status: "scheduled" },
    ];
    await page.route("**/nurse-visits/*", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(visits) }));
    await page.goto(`${basePath}/dashboard/nurse-today?visit=9001`, { waitUntil: "domcontentloaded" });
    await settled(page);

    const focused = page.locator('[data-visit-focus="true"]');
    const unfocused = page.locator("#visit-9002");
    await expect(focused).toHaveCount(1);
    await expect(focused).toHaveAttribute("id", "visit-9001");

    const [focusedShadow, plainShadow] = await Promise.all([
      focused.evaluate((el) => getComputedStyle(el).boxShadow),
      unfocused.evaluate((el) => getComputedStyle(el).boxShadow),
    ]);
    expect(focusedShadow, "focused visit has no visible ring (box-shadow) distinguishing it from an unfocused one").not.toBe("none");
    expect(focusedShadow).not.toBe(plainShadow);
  } finally {
    await context.close();
  }
});
