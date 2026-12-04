import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * FLOW-003 — Patient → Doctor: a patient's own daily check-in, recorded through
 * Patient Today's real control, appears under that exact patient in Patient 360,
 * and a normal entry creates no alert or action item for the doctor.
 *
 * WRITES one daily check-in (the server keeps one per day) for the credentialed
 * synthetic patient UZCURE_FLOW_PATIENT_ID. When that patient already checked in
 * today, the write is not repeated: the test verifies the stored entry's
 * projection instead and says so in its annotations.
 */
const writesEnabled = process.env.UZCURE_FLOW_WRITES === "1";
const patientId = Number(process.env.UZCURE_FLOW_PATIENT_ID ?? "0");

async function getJson<T>(page: Page, path: string): Promise<T> {
  return page.evaluate(async ({ base, path }) => (await fetch(`${base}${path}`, { credentials: "include" })).json(), { base: apiBase, path });
}

test.describe("FLOW-003 patient check-in reaches the doctor without a fabricated alert", () => {
  test.skip(!writesEnabled || !patientId, "records a daily check-in: needs UZCURE_FLOW_WRITES=1 and a synthetic UZCURE_FLOW_PATIENT_ID");

  test("check-in → Patient 360 symptoms for the same patient; no new alert or action item", async ({ browser }) => {
    test.setTimeout(120_000);
    const doctorContext = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
    const patientContext = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const doctor = await doctorContext.newPage();
      await doctor.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
      type Queue = { counts: Record<string, number>; blocks: Record<string, Array<{ patient_id?: number | null; event_type?: string }>> };
      type Chart = { alert_count?: number; recent_symptoms?: Array<{ log_date: string; pain_score: number | null }> };
      const queueBefore = await getJson<Queue>(doctor, "/doctor/today");
      const chartBefore = await getJson<Chart>(doctor, `/doctor-patient/patient/${patientId}/chart`);

      const patient = await patientContext.newPage();
      const checkinRead = patient.waitForResponse((r) => r.url().endsWith("/checkin/today"));
      await patient.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      const existing = (await (await checkinRead).json()) as { has_checked_in?: boolean; pain_score?: number | null; log_date?: string | null };

      let pain: number;
      if (existing.has_checked_in && typeof existing.pain_score === "number") {
        pain = existing.pain_score;
        test.info().annotations.push({ type: "write", description: `already checked in today (pain ${pain}); projection verified without a second write` });
      } else {
        const slider = patient.getByLabel("Pain level from 0 to 10");
        await slider.focus();
        await slider.press("ArrowRight");
        await slider.press("ArrowRight");
        pain = Number(await slider.inputValue());
        const saved = patient.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/checkin/daily"));
        await patient.getByRole("button", { name: /^Save/ }).first().click();
        const response = await saved;
        expect([200, 201]).toContain(response.status());
        test.info().annotations.push({ type: "write", description: `POST /checkin/daily ${response.status()} pain ${pain}` });
      }

      // Doctor: the same patient's chart shows today's entry with that pain score.
      const chartAfter = await getJson<Chart>(doctor, `/doctor-patient/patient/${patientId}/chart`);
      const today = chartAfter.recent_symptoms?.[0];
      expect(today?.pain_score).toBe(pain);
      await doctor.goto(`${basePath}/dashboard/patient-chart?patient_id=${patientId}`, { waitUntil: "domcontentloaded" });
      const symptoms = doctor.locator("#p360-symptoms [data-row]:has([data-cell])").first();
      await expect(symptoms).toContainText(String(pain), { timeout: 20_000 });

      // A normal entry is not an alarm: no new chart alert, no new action item for this patient.
      expect(chartAfter.alert_count ?? 0).toBe(chartBefore.alert_count ?? 0);
      const queueAfter = await getJson<Queue>(doctor, "/doctor/today");
      const forPatient = (queue: Queue) => ["needs_action", "review_soon"].flatMap((key) => queue.blocks[key] ?? []).filter((item) => item.patient_id === patientId && item.event_type !== "plan_pending_approval").length;
      expect(forPatient(queueAfter), "a normal check-in raised a doctor action item").toBe(forPatient(queueBefore));
    } finally {
      await doctorContext.close();
      await patientContext.close();
    }
  });
});
