import { expect, test, type BrowserContext } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * Patient Progress distinguishes ABSENT from ZERO (PLANUI-004 / REC-001 class).
 *
 * THE DEFECT. `GET /outcomes/my/summary` answered `trends.pain: "stable"` and
 * `compliance.rate: 0` for a patient with no pain assessment and nothing
 * scheduled, so a patient with no data read "Pain trend: Stable" and
 * "Adherence 0%" (staging, real Chrome). Backend PR #94 (0513c4cf) now sends
 * `null` for both. This barrier holds the page to the distinction from both
 * sides, because frontend and backend deploy separately:
 *
 *   - no data (new contract)        → the empty state; no "%", no trend
 *   - `rate: 0, total: 0` (old API) → still no "Adherence 0%": nothing was
 *                                     scheduled, so there is no measurement
 *   - `rate: 0, total: 5`           → "0%" IS shown: zero done of five is real
 *   - a pain assessment of 0/10     → shown as 0, not dropped as falsy
 *   - adherence 35%                 → shown without an invented red verdict
 *                                     (the page coloured <40% "danger" on a
 *                                     frontend cut-off no clinician supplied)
 *   - assessment names              → in the reader's language, not English
 *
 * plus the unstubbed local response of the signed-in synthetic patient.
 */

type Summary = Record<string, unknown>;

const EMPTY_TITLE: Record<string, string> = {
  en: "No progress recorded yet.",
  ru: "Прогресс пока не зафиксирован.",
};

async function openProgress(context: BrowserContext, summary: Summary | null) {
  const page = await context.newPage();
  if (summary) {
    await page.route("**/outcomes/my/summary", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(summary) }),
    );
  }
  const response = page.waitForResponse((r) => r.url().includes("/outcomes/my/summary"));
  await page.goto(`${basePath}/dashboard/patient-progress`, { waitUntil: "domcontentloaded" });
  const payload = await (await response).json();
  const main = page.locator("main");
  await expect(main.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 20_000 });
  return { page, main, payload };
}

const base = { patient_id: 1, assessments: {}, summary: null };
const period = { period_days: 7, period: "7 days" };

test.describe("patient progress: absent is not zero", () => {
  test("unstubbed: the synthetic patient's real summary renders no fabricated adherence or trend", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const { main, payload } = await openProgress(context, null);
      const text = await main.innerText();
      if (payload.compliance?.rate == null || payload.compliance?.total === 0) {
        expect(text, "adherence rendered although the API has no adherence measurement").not.toMatch(/Adherence\s*\d+\s*%/);
      }
      if (payload.trends?.pain == null) {
        expect(text, "a pain trend rendered although the API sent none").not.toMatch(/Pain trend/);
      }
    } finally {
      await context.close();
    }
  });

  for (const lang of ["en", "ru"] as const) {
    test(`no data at all → empty state, no percentage (${lang})`, async ({ browser }) => {
      const context = await workspaceContext(browser, "patient", apiBase, basePath, lang);
      try {
        const { main } = await openProgress(context, {
          ...base,
          compliance: { rate: null, completed: 0, total: 0, ...period },
          trends: { pain: null, avg_pain_this_week: null, avg_pain_last_week: null },
        });
        await expect(main).toContainText(EMPTY_TITLE[lang]);
        await expect(main).not.toContainText("%");
      } finally {
        await context.close();
      }
    });
  }

  test("old contract rate 0 with nothing scheduled → no 'Adherence 0%'", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const { main } = await openProgress(context, {
        ...base,
        compliance: { rate: 0, completed: 0, total: 0, ...period },
        trends: { pain: null, avg_pain_this_week: null, avg_pain_last_week: null },
      });
      await expect(main).not.toContainText("0%");
      await expect(main).toContainText(EMPTY_TITLE.en);
    } finally {
      await context.close();
    }
  });

  test("measured zero stays zero: 0 of 5 done is 0%, a 0/10 pain score is shown", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const { main } = await openProgress(context, {
        ...base,
        assessments: { pain: { score_value: 0, score_max: 10, score_unit: null, body_region: null, assessed_at: "2026-09-16T08:00:00Z", tool: "NRS" } },
        compliance: { rate: 0, completed: 0, total: 5, ...period },
        trends: { pain: null, avg_pain_this_week: 0, avg_pain_last_week: null },
      });
      await expect(main).toContainText("0%");
      await expect(main).toContainText("0/5");
      const assessment = main.locator("[data-assessment]").filter({ hasText: "NRS" });
      await expect(assessment).toContainText(/0\s*\/\s*10/);
      await expect(main).toContainText("Avg pain this week");
    } finally {
      await context.close();
    }
  });

  test("adherence value carries no frontend-invented danger verdict", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const { page, main } = await openProgress(context, {
        ...base,
        compliance: { rate: 35, completed: 7, total: 20, ...period },
        trends: { pain: null, avg_pain_this_week: null, avg_pain_last_week: null },
      });
      await expect(main).toContainText("35%");
      const badgeClass = await page.locator("main").getByText("35%", { exact: true }).first().getAttribute("class");
      expect(badgeClass ?? "", "adherence badge painted with a danger/warning tone from a frontend cut-off").not.toMatch(/danger|warning|destructive/);
    } finally {
      await context.close();
    }
  });

  test("assessment names are in the reader's language (ru)", async ({ browser }) => {
    const context = await workspaceContext(browser, "patient", apiBase, basePath, "ru");
    try {
      const { main } = await openProgress(context, {
        ...base,
        assessments: {
          rom: { score_value: 95, score_max: 140, score_unit: "°", body_region: null, assessed_at: "2026-09-16T08:00:00Z", tool: null },
          quality_of_life: { score_value: 62, score_max: 100, score_unit: null, body_region: null, assessed_at: null, tool: null },
        },
        compliance: { rate: null, completed: 0, total: 0, ...period },
        trends: { pain: null, avg_pain_this_week: null, avg_pain_last_week: null },
      });
      await expect(main).not.toContainText("Range of");
      await expect(main).not.toContainText("Quality of life");
      await expect(main).not.toContainText("Recorded by your care team");
    } finally {
      await context.close();
    }
  });
});
