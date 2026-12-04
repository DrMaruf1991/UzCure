import { expect, test } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "https://api.uzcure.com/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * BARRIER for the plan-review priority-mapping root fix.
 *
 * be/app/services/notification_surfaces.py assigns notification_type
 * "plan_requires_review" backend priority "critical" (PLAN_REQUIRES_REVIEW ->
 * ("critical", ACTION_REQUIRED)) purely so it sorts/pages as urgent. Patient
 * 360's alert table (components/patient-chart-gate.tsx) used to render
 * `alert.priority` verbatim through `priorityTone`/`p360Priority_*`, so
 * "Plan needs your review" showed in the identical red "Critical" badge as a
 * real vitals/red-flag safety alert -- indistinguishable to the reading
 * clinician.
 *
 * The fix keys off `alert.notification_type === "plan_requires_review"` and
 * re-presents ONLY that type as "Due" (warning tone), while every other
 * notification_type -- including a genuinely critical one -- still renders
 * its true backend priority and danger tone. This spec proves both halves:
 * the plan-review item is downgraded, and a real critical alert is not.
 */
test.describe("patient 360 does not present a plan-review workflow item as a critical safety alert", () => {
  test("plan_requires_review renders Due; a real critical alert still renders Critical", async ({ browser }) => {
    const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
    try {
      const page = await context.newPage();

      const patientId = 990001;
      await page.route("**/doctor-patient/my*", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify([
            {
              patient_id: patientId,
              name: "Barrier Test Patient",
              diagnosis: "Rotator cuff repair",
              assignment_role: "primary",
              assigned_at: "2026-08-01T00:00:00Z"
            }
          ])
        });
      });
      await page.route(`**/doctor-patient/patient/${patientId}/chart*`, async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            patient_id: patientId,
            medications: [],
            active_medication_count: 0,
            recent_symptoms: [],
            alert_count: 2,
            alerts: [
              {
                id: 1,
                title: "Plan needs your review",
                body: "Escalation triggered a review.",
                priority: "critical",
                notification_type: "plan_requires_review",
                created_at: "2026-09-10T08:00:00Z"
              },
              {
                id: 2,
                title: "Red-flag pain score reported",
                body: "Pain score 9/10 with new numbness.",
                priority: "critical",
                notification_type: "patient_red_flag",
                created_at: "2026-09-11T09:00:00Z"
              }
            ],
            mdt_owner: null,
            recent_task_executions: []
          })
        });
      });
      await page.route(`**/plans/patient/${patientId}*`, async (route) => {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) });
      });

      await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${patientId}`, {
        waitUntil: "domcontentloaded"
      });

      const alertsPanel = page.locator("#p360-alerts");
      await expect(alertsPanel).toContainText("Plan needs your review");
      await expect(alertsPanel).toContainText("Red-flag pain score reported");

      const planReviewRow = alertsPanel.getByRole("row", { name: /Plan needs your review/i });
      const redFlagRow = alertsPanel.getByRole("row", { name: /Red-flag pain score reported/i });

      // The workflow item must read "Due", never "Critical".
      await expect(planReviewRow.getByText("Due", { exact: true })).toBeVisible();
      await expect(planReviewRow.getByText("Critical", { exact: true })).toHaveCount(0);

      // A real critical alert must be unaffected by the mapping.
      await expect(redFlagRow.getByText("Critical", { exact: true })).toBeVisible();
    } finally {
      await context.close();
    }
  });
});
