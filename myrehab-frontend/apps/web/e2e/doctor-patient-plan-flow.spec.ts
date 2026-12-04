import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * FLOW-001 — Doctor approval → the exact plan/version in Patient 360 and the
 * patient's own Today and Plan; an unapproved candidate stays hidden.
 *
 * WRITES. Runs only against a writable synthetic tenant in LLM_FIXTURE_MODE
 * (no provider calls): UZCURE_FLOW_WRITES=1, UZCURE_FLOW_PATIENT_ID of a
 * synthetic patient assigned to the signing-in doctor, and that patient's own
 * credentials in UZCURE_TEST_PATIENT_PHONE / _PASSWORD. Each run creates its own
 * generation job (unique Idempotency-Key, "O1 FLOW-001" case text), approves it
 * through the real review control, and supersedes that patient's previous
 * plan — so it never runs against shared demo patients.
 *
 * Proof chain retained in the test output: job id → approve-activate response
 * (plan_id, version_number, status) → Patient 360 row → patient API + screens.
 */
const writesEnabled = process.env.UZCURE_FLOW_WRITES === "1";
const patientId = Number(process.env.UZCURE_FLOW_PATIENT_ID ?? "0");

async function api<T>(page: Page, path: string, init: { method?: string; body?: unknown; headers?: Record<string, string> } = {}): Promise<{ status: number; body: T }> {
  return page.evaluate(
    async ({ base, path, init }) => {
      const csrf = document.cookie.split("; ").find((c) => c.startsWith("mr_csrf="))?.slice("mr_csrf=".length);
      const response = await fetch(`${base}${path}`, {
        method: init.method ?? "GET",
        credentials: "include",
        headers: {
          Accept: "application/json",
          ...(init.body ? { "Content-Type": "application/json" } : {}),
          ...(csrf && init.method && init.method !== "GET" ? { "X-CSRF-Token": decodeURIComponent(csrf) } : {}),
          ...(init.headers ?? {}),
        },
        body: init.body ? JSON.stringify(init.body) : undefined,
      });
      const text = await response.text();
      return { status: response.status, body: (text ? JSON.parse(text) : null) as never };
    },
    { base: apiBase, path, init },
  );
}

test.describe("FLOW-001 doctor approval reaches the patient", () => {
  test.skip(!writesEnabled || !patientId, "creates, approves and delivers a plan: needs UZCURE_FLOW_WRITES=1 and a synthetic UZCURE_FLOW_PATIENT_ID");

  test("approved candidate → same plan/version in Patient 360, patient Today and Plan; the candidate is hidden before approval", async ({ browser }) => {
    test.setTimeout(420_000);
    const runId = `${Date.now()}`;
    const doctorContext = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
    const patientContext = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const doctor = await doctorContext.newPage();
      const patient = await patientContext.newPage();
      await doctor.goto(`${basePath}/dashboard/today`, { waitUntil: "domcontentloaded" });
      await patient.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });

      const before = await api<{ plan_id: number | null }>(patient, "/dashboard/today");
      expect(before.status).toBe(200);

      // Candidate: a new fixture-mode generation for this patient.
      const created = await api<{ job_id: string }>(doctor, "/plans/jobs", {
        method: "POST",
        headers: { "Idempotency-Key": `o1-flow001-${runId}` },
        body: {
          patient_id: patientId,
          case_history_text: `O1 FLOW-001 ${runId}. 58-year-old woman, right total knee arthroplasty 21 days ago for primary osteoarthritis; uncomplicated, wound healed, no signs of deep vein thrombosis. Walks indoors with one crutch, knee flexion 85 degrees, extension lag 5 degrees, pain 3/10 walking, 1/10 at rest. Controlled hypertension on amlodipine 5 mg daily. Goal: independent community walking and stairs within 8 weeks.`,
          output_language: "en",
          clinician_language: "en",
        },
      });
      expect([200, 202]).toContain(created.status);
      const jobId = created.body.job_id;
      await expect
        .poll(async () => (await api<{ status: string }>(doctor, `/plans/jobs/${jobId}`)).body.status, { timeout: 240_000, intervals: [3_000] })
        .toBe("succeeded");
      test.info().annotations.push({ type: "job_id", description: jobId });

      // Unapproved: the patient still sees the plan they had before, not this candidate.
      const hidden = await api<{ plan_id: number | null; has_plan: boolean | null }>(patient, "/dashboard/today");
      expect(hidden.body.plan_id, "an unapproved candidate reached the patient").toBe(before.body.plan_id);

      // Doctor approves through the review screen's own control.
      await doctor.goto(`${basePath}/dashboard/composer?job_id=${jobId}`, { waitUntil: "domcontentloaded" });
      await doctor.getByTestId("plan-workspace").waitFor({ state: "visible", timeout: 90_000 });
      for (const accept of await doctor.getByTestId("finding-disposition-accept").all()) await accept.check();
      const withoutVideo = doctor.getByRole("button", { name: "Accept without video" });
      while (await withoutVideo.count()) await withoutVideo.first().click();
      await doctor.getByLabel("Approval note").fill(`O1 FLOW-001 ${runId}: reviewed against the synthetic case; supervision arranged.`);
      const approval = doctor.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`/plans/jobs/${jobId}/approve-activate`));
      await doctor.getByTestId("approve-activate").click();
      const approvalResponse = await approval;
      expect(approvalResponse.status()).toBe(201);
      const receipt = (await approvalResponse.json()) as { plan_id: number; version_number: number; status: string; patient_id: number };
      test.info().annotations.push({ type: "receipt", description: JSON.stringify(receipt) });
      expect(receipt.patient_id).toBe(patientId);
      expect(receipt.status).toBe("delivered");
      await expect(doctor.getByTestId("activation-receipt")).toHaveAttribute("data-plan-id", String(receipt.plan_id));

      // Patient 360: the same plan, delivered, under the same patient id.
      await doctor.goto(`${basePath}/dashboard/patient-chart?patient_id=${patientId}`, { waitUntil: "domcontentloaded" });
      const row = doctor.locator(`#p360-plans tr[data-plan-id="${receipt.plan_id}"]`);
      await expect(row).toHaveCount(1, { timeout: 30_000 });
      await expect(row.getByTestId("patient360-delivered")).toBeVisible();
      await expect(row.locator("td[data-version]")).toHaveAttribute("data-version", String(receipt.version_number));

      // Patient: Today and Plan are bound to that plan id.
      const today = await api<{ has_plan: boolean; plan_id: number; tasks: Array<{ name: string; plan_id: number }> }>(patient, "/dashboard/today");
      expect(today.body.has_plan).toBe(true);
      expect(today.body.plan_id).toBe(receipt.plan_id);
      const current = await api<{ plan: ({ plan_id?: number; id?: number; version_number?: number } & Record<string, unknown>) | null }>(patient, "/plans/my/current");
      expect(current.body.plan?.plan_id ?? current.body.plan?.id).toBe(receipt.plan_id);
      expect(current.body.plan?.version_number).toBe(receipt.version_number);

      await patient.goto(`${basePath}/dashboard/patient-today`, { waitUntil: "domcontentloaded" });
      await expect(patient.locator("main")).not.toContainText("No active plan", { timeout: 20_000 });
      // The plan carries no stop criteria, emergency action or home monitoring (removed 2026-10-01).
      for (const retired of ["emergency_stop_criteria", "emergency_action", "monitoring_parameters"])
        expect(Object.keys(current.body.plan ?? {}), retired).not.toContain(retired);
      for (const task of today.body.tasks.slice(0, 3)) {
        if (task.name) await expect(patient.locator("main")).toContainText(task.name);
      }
      await patient.goto(`${basePath}/dashboard/patient-plan`, { waitUntil: "domcontentloaded" });
      await expect(patient.locator("main")).not.toContainText("You do not have an active plan", { timeout: 20_000 });
    } finally {
      await doctorContext.close();
      await patientContext.close();
    }
  });

  test("FLOW-012: the plan-change notice opens the current plan; the superseded plan is not presented as current", async ({ browser }) => {
    test.setTimeout(120_000);
    const patientContext = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      const patient = await patientContext.newPage();
      await patient.goto(`${basePath}/dashboard/patient-notifications`, { waitUntil: "domcontentloaded" });
      const current = await api<{ plan: { plan_id?: number } | null }>(patient, "/plans/my/current");
      const currentId = current.body.plan?.plan_id;
      expect(currentId, "run FLOW-001 first: the patient needs a delivered plan").toBeTruthy();
      const feed = await api<{ notifications: Array<{ id: number; type: string; deep_link: string | null }> }>(patient, "/patient/notifications?filter_type=all&limit=50");
      const planNotices = feed.body.notifications.filter((n) => /^\/plans\/\d+$/.test(n.deep_link ?? ""));
      test.info().annotations.push({ type: "plan notices", description: JSON.stringify(planNotices.slice(0, 5)) });
      const notice = planNotices.find((n) => n.deep_link === `/plans/${currentId}`);
      expect(notice, `no patient notification links to the current plan ${currentId} (types seen: ${[...new Set(feed.body.notifications.map((n) => n.type))].join(", ")})`).toBeTruthy();

      await patient.reload({ waitUntil: "domcontentloaded" });
      const item = patient.locator(`main li[data-notification-id="${notice!.id}"]`);
      await expect(item.locator("[data-href]")).toHaveAttribute("data-href", `/dashboard/patient-plan?plan=${currentId}`, { timeout: 20_000 });
      await item.locator("[data-href]").click();
      await expect(patient).toHaveURL(new RegExp(`/dashboard/patient-plan\\?plan=${currentId}$`));
      await expect(patient.locator("main")).not.toContainText("You do not have an active plan", { timeout: 20_000 });

      // An older plan notice must not open the superseded plan as if it were current.
      const older = planNotices.find((n) => n.deep_link !== `/plans/${currentId}`);
      if (older) {
        const olderId = Number(older.deep_link!.split("/").pop());
        const olderRead = await api<{ plan: { plan_id?: number; is_current_version?: boolean } | null }>(patient, `/plans/my/current?plan_id=${olderId}`);
        test.info().annotations.push({ type: "older plan read", description: JSON.stringify({ olderId, status: olderRead.status, plan: olderRead.body.plan?.plan_id ?? null }) });
        // The API still serves the replaced version without a "current" flag
        // (coord/requests/backend-o1-superseded-plan-served-as-current.md, annotated above).
        // What the patient sees must not present it as current, and opening it records nothing.
        const openedWrites: string[] = [];
        patient.on("request", (r) => { if (r.method() === "POST" && /\/plans\/\d+\/delivery\//.test(r.url())) openedWrites.push(r.url()); });
        await patient.goto(`${basePath}/dashboard/patient-plan?plan=${olderId}`, { waitUntil: "domcontentloaded" });
        await expect(patient.getByRole("status").filter({ hasText: "replaced by a newer version" })).toBeVisible({ timeout: 20_000 });
        await expect(patient.locator("main")).not.toContainText("I have read and understood this plan");
        expect(openedWrites, "a replaced plan recorded delivery activity").toEqual([]);
      }
    } finally {
      await patientContext.close();
    }
  });
});
