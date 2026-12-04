/* The MDT page: the call among doctors and the patient's record, on stubbed API
 * answers. What the page says, not the data behind it. */
import { expect, test, type Page } from "@playwright/test";

import { resolveTodayLink } from "../src/components/today/links";
import { chooseOption } from "./support/kit-select";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const SESSION = {
  session_id: 5, patient_id: 1, patient_label: "Patient #1", status: "accepted", conference_type: "case_review",
  urgency: "routine", scheduled_start: "2026-09-24T15:00:00+05:00", scheduled_end: "2026-09-24T15:45:00+05:00",
  timezone: "Asia/Tashkent", source_scope: "own_clinic", requesting_doctor_id: 7, requesting_doctor_name: "Doctor",
  invitations: [
    { user_id: 8, status: "accepted", name: "Dr Colleague", clinic_name: "QA Clinic" },
    { user_id: 9, status: "accepted", name: "Dr Outside", clinic_name: "Specialist Hospital" },
  ],
};
const COLLEAGUE = { user_id: 8, full_name: "Dr Colleague", specialty: "neurology", clinic_name: "QA Clinic", is_verified: true };
const OUTSIDE = { user_id: 9, full_name: "Dr Outside", specialty: "neurology", clinic_name: "Specialist Hospital", is_verified: true, access_scope: "full_case" };
// Not yet on the case: the one "Invite more" can add.
const SPECIALIST = { user_id: 10, full_name: "Dr Cardiology", specialty: "cardiology", clinic_name: "Heart Centre", is_verified: true, access_scope: "full_case" };

type Options = {
  slowJoin?: boolean;
  lang?: string;
  join?: Record<string, unknown>;
  record?: Record<string, unknown>;
  dashboard?: Record<string, unknown>;
  toolkit?: boolean;
};

async function openMdt(page: Page, options: Options = {}) {
  await page.addInitScript((value) => localStorage.setItem("myrehab_lang", value), options.lang ?? "en");
  if (options.slowJoin) {
    await page.addInitScript(() => {
      const w = window as unknown as Record<string, unknown>;
      w.__closedAfterJoin = false;
      let configured = false;
      const needsConfig = () => { if (!configured) throw new Error("UIToolkit config is required. Call joinSession method first"); };
      w.UIToolkit = {
        joinSession: async () => { configured = true; await new Promise((resolve) => setTimeout(resolve, 1500)); w.__joined = true; },
        closeSession: async () => { if (w.__joined) w.__closedAfterJoin = true; },
        onSessionClosed: needsConfig,
        offSessionClosed: needsConfig,
      };
    });
  }
  if (options.toolkit) {
    // A toolkit already on the page is reused (lib/zoom-toolkit.ts), so the CDN is never reached.
    await page.addInitScript(() => {
      const w = window as unknown as Record<string, unknown>;
      // Like the real toolkit (seen live on staging): listeners before joinSession throw.
      let configured = false;
      const needsConfig = () => { if (!configured) throw new Error("UIToolkit config is required. Call joinSession method first"); };
      w.UIToolkit = {
        joinSession: async (element: HTMLElement, config: unknown) => { configured = true; w.__zoomJoined = config; element.dataset.joined = "yes"; },
        closeSession: async () => { w.__zoomClosed = true; },
        onSessionClosed: needsConfig,
        offSessionClosed: needsConfig,
      };
    });
  }
  await page.route("**/api/auth/session-context", (route) =>
    route.fulfill({ json: { role: "doctor", user_id: 7, full_name: "Doctor", current_clinic_slug: "main", workspace_session: true, csrf_token: "test" } }),
  );
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ json: { id: 7, role: "doctor", full_name: "Doctor", phone: "+998900000000", is_verified: true, specialty: "physical_rehabilitation", specialty_verified: true } }),
  );
  await page.route("**/api/eb-feed/profession", (route) =>
    route.fulfill({ json: { profession: "doctor", specialty: "physical_rehabilitation", specialty_verified: true } }),
  );
  const calls: Array<{ method: string; path: string; body: unknown }> = [];
  await page.route("**/api/mdt/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^.*\/api/, "");
    calls.push({ method: request.method(), path: path + url.search, body: request.postData() ? request.postDataJSON() : null });
    const json = (body: unknown) => route.fulfill({ json: body });
    if (path === "/mdt/dashboard") return json({ today_meetings: [SESSION], upcoming_meetings: [], pending_invitations: [], pending_access_requests: [], live_meetings: [], completed_recent: [], decisions_pending: 0, notification_status: "unknown", notification_leads: {}, ...options.dashboard });
    if (path === "/mdt/patients/search") return json({ results: [{ patient_id: 1, label: "Patient #1" }] });
    if (path === "/mdt/eligible-doctors") return json({ doctors: url.searchParams.get("patient_id") ? [OUTSIDE, SPECIALIST, COLLEAGUE] : [COLLEAGUE] });
    if (path === "/mdt/access-requests/approved") return json({ requests: [] });
    if (path === `/mdt/sessions/${SESSION.session_id}`) return json({ session: SESSION, audit_tail: [] });
    if (path.endsWith("/case-packet")) return json({ case_packet: { patient_label: "Patient #1", privacy_level: "full_case", question_for_mdt: "Can intensity safely increase?", reason_referral: "Plateau" } });
    if (path.endsWith("/decisions")) return json({ decisions: [] });
    if (path.endsWith("/recommendations")) return json({ recommendations: [] });
    if (path.endsWith("/plan-change-proposals")) return json({ proposals: [] });
    if (path.endsWith("/join")) return json(options.join ?? { join_allowed: false, reason: "video_unavailable", session_id: 5 });
    if (path.endsWith("/patient-record")) return json(options.record ?? { available: false, reason: "case_limited" });
    if (path.endsWith("/invite")) return json({ refused_invitees: [], notifications_queued: 1 });
    return json({});
  });
  await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: "domcontentloaded" });
  return calls;
}

const ALLOWED = { join_allowed: true, session_id: 5, meeting_id: 3, display_name: "Doctor", video_sdk: { token: "t0k3n", session_name: "mdt_3" } };

test("a call that is not open yet says when it opens, never that it is ready", async ({ page }) => {
  await openMdt(page, { join: { join_allowed: false, reason: "too_early", opens_at: "2026-09-24T14:45:00+05:00", session_id: 5 } });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-join-state")).toContainText("The call opens at");
  await expect(page.getByText("Access to the live session is ready.")).toHaveCount(0);
});

test("a closed case says its call has ended", async ({ page }) => {
  await openMdt(page, { join: { join_allowed: false, reason: "closed", session_id: 5 } });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-join-state")).toContainText("is closed");
});

test("an allowed join opens the call with the server's token, session and name", async ({ page }) => {
  await openMdt(page, { join: ALLOWED, toolkit: true });
  await page.getByRole("button", { name: "Join" }).first().click();
  const call = page.getByTestId("mdt-video-call");
  await expect(call.locator("[data-joined=yes]")).toBeVisible();
  const joined = await page.evaluate(() => (window as unknown as { __zoomJoined: Record<string, unknown> }).__zoomJoined);
  expect([joined.videoSDKJWT, joined.sessionName, joined.userName]).toEqual(["t0k3n", "mdt_3", "Doctor"]);
  // Live on staging the preview screen made joinSession reject ("Timed out waiting for session
  // to join") while a doctor was still on it; the call joins directly, devices are set in-call.
  expect((joined.featuresOptions as Record<string, { enable: boolean }>).preview.enable).toBe(false);
});

test("the video that cannot load says so", async ({ page }) => {
  await page.route("https://source.zoom.us/**", (route) => route.abort());
  await openMdt(page, { join: ALLOWED });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-video-call")).toContainText("The video could not load in this browser.");
});

test("leaving the call closes it", async ({ page }) => {
  await openMdt(page, { join: ALLOWED, toolkit: true });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-video-call").locator("[data-joined=yes]")).toBeVisible();
  await page.getByRole("button", { name: "Leave the call" }).click();
  await expect(page.getByTestId("mdt-video-call")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __zoomClosed?: boolean }).__zoomClosed)).toBe(true);
});

test("opening another case closes the live call", async ({ page }) => {
  const other = { ...SESSION, session_id: 6, patient_label: "Patient #2" };
  await openMdt(page, { join: ALLOWED, toolkit: true, dashboard: { today_meetings: [SESSION, other] } });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-video-call").locator("[data-joined=yes]")).toBeVisible();
  await page.getByRole("button", { name: "Consilium decisions" }).nth(1).click();
  await expect(page.getByTestId("mdt-video-call")).toHaveCount(0);
});

const RECORD = {
  available: true,
  patient: { id: 1, name: "Aziz Karimov", date_of_birth: "1961-03-02" },
  chart: {
    patient_id: 1,
    medications: [{ drug_name: "Baclofen", dose: "10 mg", frequency: "twice daily", drug_class: null, indication: "Spasticity", is_active: true }],
    active_medication_count: 1,
    recent_symptoms: [{ log_date: "2026-09-20", pain_score: 4, pain_location: "left knee", fatigue_level: null, has_swelling: null, flare_type: null, notes: null }],
    last_symptom: null,
    alerts: [{ id: 1, title: "Missed three sessions", body: null, priority: "high", notification_type: null, created_at: "2026-09-21T09:00:00+05:00" }],
    alert_count: 1,
    mdt_owner: null,
    recent_task_executions: [{ task_id: 1, plan_id: 3, plan_exercise_id: 4, exercise_name: "Supervised walking", scheduled_date: "2026-09-22", status: "completed", prescribed_sets: 1, prescribed_reps: 1, prescribed_duration_minutes: 10, completed_sets: 1, completed_reps: 1, completed_duration_minutes: 10, pain_level_before: null, pain_level_after: null, difficulty_rating: null, completed_at: null }],
    clinical_context: [
      { field: "diagnosis", value: "Left MCA infarct", field_state: "present", source: "patient_record", observed_at: null, domain: "diagnosis" },
      { field: "primary_diagnosis", value: null, field_state: "not_recorded", source: "none", observed_at: null, domain: "diagnosis" },
    ],
    rehabilitation_context: [{ field: "barthel_index", value: null, field_state: "not_recorded", source: "none", observed_at: null, domain: "function" }],
  },
  plan: { id: 3, diagnosis: "Post-stroke", status: "active", current_phase_number: 1, total_phases: 3, duration_weeks: 6, exercises: [{ id: 4, name: "Supervised walking", phase_number: 1, sets: 1, reps: 1, hold_seconds: null, duration_minutes: 10, frequency: "daily", days_per_week: 7 }] },
  labs: [{ id: 1, patient_id: 1, test_name: "creatinine", value: 83, unit: "umol/L", reference_min: 62, reference_max: 106, is_abnormal: false, collected_at: "2026-09-17T09:00:00+05:00", is_current: true }],
  vitals: [{ id: 1, patient_id: 1, systolic_bp: 128, diastolic_bp: 82, heart_rate: 72, spo2: 97, temperature: 36.6, recorded_at: "2026-09-23T08:00:00+05:00", alerts: [] }],
  documents: [{ id: 1, kind: "lab", filename: "blood.txt", created_at: "2026-09-17T10:00:00+05:00", text: "Haemoglobin 136 g/L" }],
};

test("an opened case shows every section of the patient's record", async ({ page }) => {
  await openMdt(page, { record: RECORD });
  await page.getByRole("button", { name: "Consilium decisions" }).first().click();
  const record = page.getByTestId("mdt-patient-record");
  await expect(record).toContainText("Aziz Karimov");
  await expect(record).toContainText("Left MCA infarct");
  await expect(record).toContainText("Missed three sessions");
  for (const [tab, text] of [["Medications", "Baclofen"], ["Rehab plan", "Supervised walking"], ["Lab results", "creatinine"], ["Vital signs", "128/82"], ["Documents", "blood.txt"]]) {
    await record.getByRole("tab", { name: tab }).click();
    await expect(record.locator("[data-mdt-record-panel]")).toContainText(text);
  }
  await record.getByRole("button", { name: "Show text" }).click();
  await expect(record).toContainText("Haemoglobin 136 g/L");
});

for (const [reason, text] of [
  ["outside_access_not_approved", "no approved access request"],
  ["outside_access_limited", "is limited"],
  ["case_limited", "limited packet"],
  ["case_closed", "is closed"],
  ["access_expired", "14 days"],
]) {
  test(`a withheld record says why (${reason})`, async ({ page }) => {
    await openMdt(page, { record: { available: false, reason } });
    await page.getByRole("button", { name: "Consilium decisions" }).first().click();
    await expect(page.getByTestId("mdt-patient-record")).toContainText(text);
  });
}

test("the record lists every clinical field with the condition the server states for it", async ({ page }) => {
  // Since 2026-10-18 the chart builder states every vocabulary field (present / not_recorded / a
  // clinician's statement); the client no longer pads absent fields with "unknown" rows.
  await openMdt(page, { record: RECORD });
  await page.getByRole("button", { name: "Consilium decisions" }).first().click();
  const record = page.getByTestId("mdt-patient-record");
  await expect(record.locator('tr[data-uz-field="diagnosis"][data-uz-state="present"]')).toHaveCount(1);
  await expect(record.locator('tr[data-uz-field="primary_diagnosis"][data-uz-state="not_recorded"]')).toHaveCount(1);
  await expect(record.locator('tr[data-uz-field="barthel_index"][data-uz-state="not_recorded"]')).toHaveCount(1);
  await expect(record.locator('[data-uz-state="unknown"]')).toHaveCount(0);
});

test("participants are named with their clinic", async ({ page }) => {
  await openMdt(page);
  await page.getByRole("button", { name: "Consilium decisions" }).first().click();
  await expect(page.getByText("Dr Outside, Specialist Hospital: Accepted")).toBeVisible();
});

test("choosing a patient offers the outside doctors approved for them, and the case shares the full record", async ({ page }) => {
  const calls = await openMdt(page);
  await page.getByText("Create case conference").first().click();
  // The kit Select (Base UI listbox) replaced the native <select>.
  await chooseOption(page.getByLabel("Selected patient"), "1");
  await expect(page.getByRole("button", { name: /Dr Outside/ })).toBeVisible();
  expect(calls.some((c) => c.path.startsWith("/mdt/eligible-doctors") && c.path.includes("patient_id=1"))).toBe(true);
  await expect(page.getByLabel("Requested access scope")).toHaveText("Complete authorized case context");
});

test("upcoming cases are on the board", async ({ page }) => {
  await openMdt(page, { dashboard: { today_meetings: [], upcoming_meetings: [{ ...SESSION, session_id: 7, patient_label: "Patient #7" }] } });
  // The case card's heading on the board (the "next conference" preview names it too).
  await expect(page.getByRole("heading", { name: "Patient #7" })).toBeVisible();
});

test("the case owner invites more doctors", async ({ page }) => {
  const calls = await openMdt(page);
  await page.getByRole("button", { name: "Consilium decisions" }).first().click();
  const invite = page.getByTestId("mdt-invite-more");
  await expect(invite.getByRole("button", { name: /Dr Outside/ })).toHaveCount(0); // already on the case
  await invite.getByRole("button", { name: /Dr Cardiology/ }).click();
  await invite.getByRole("button", { name: "Send invitations" }).click();
  await expect.poll(() => calls.find((c) => c.path === "/mdt/sessions/5/invite")?.body).toEqual({ invited_doctor_ids: [10], channel: "in_app" });
});

test("a Today MDT item opens its own case, and one without a case opens the MDT page", () => {
  expect(resolveTodayLink({ id: 1, source: "notification", surface: "mdt", deep_link: "/mdt/sessions/5" })).toBe("/dashboard/mdt?session=5");
  expect(resolveTodayLink({ id: 2, source: "notification", surface: "mdt", deep_link: "/mdt/access-requests/3" })).toBe("/dashboard/mdt");
});

for (const [lang, opens, withheld] of [
  ["ru", "Звонок откроется в", "Консилиум закрыт"],
  ["uz", "Qoʻngʻiroq", "Konsilium yopilgan"],
  ["uz-Cyrl", "Қўнғироқ", "Консилиум ёпилган"],
] as const) {
  test(`the call and record copy is translated (${lang})`, async ({ page }) => {
    await openMdt(page, { lang, join: { join_allowed: false, reason: "too_early", opens_at: "2026-09-24T14:45:00+05:00", session_id: 5 }, record: { available: false, reason: "case_closed" } });
    // The board card's Join action, in every language.
    await page.locator("[data-mdt-session-card]").filter({ hasText: "Patient #1" }).first().locator('[data-mdt-action="join"]').click();
    await expect(page.getByTestId("mdt-join-state")).toContainText(opens);
    await expect(page.getByTestId("mdt-patient-record")).toContainText(withheld);
  });
}

test("leaving a case while its call is still connecting leaves the call once it connects", async ({ page }) => {
  const other = { ...SESSION, session_id: 6, patient_label: "Patient #2" };
  await openMdt(page, { join: ALLOWED, slowJoin: true, dashboard: { today_meetings: [SESSION, other] } });
  await page.getByRole("button", { name: "Join" }).first().click();
  await expect(page.getByTestId("mdt-video-call")).toBeVisible();
  await page.getByRole("button", { name: "Consilium decisions" }).nth(1).click();
  await expect(page.getByTestId("mdt-video-call")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __closedAfterJoin: boolean }).__closedAfterJoin), { timeout: 5000 }).toBe(true);
});

test("a session that raised a red flag says so", async ({ page }) => {
  const flagged = { ...RECORD, chart: { ...RECORD.chart, recent_task_executions: [{ ...RECORD.chart.recent_task_executions[0], status: "flagged" }] } };
  await openMdt(page, { record: flagged });
  await page.getByRole("button", { name: "Consilium decisions" }).first().click();
  const record = page.getByTestId("mdt-patient-record");
  await record.getByRole("tab", { name: "Rehab plan" }).click();
  await expect(record.locator("[data-mdt-record-panel]")).toContainText("Red flag raised");
});
