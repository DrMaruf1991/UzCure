import { expect, test, type Page, type Response } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * FLOW-004 — Doctor ↔ Patient messaging, through the real web controls.
 *
 * WRITES. This spec sends real messages. It runs only against a writable
 * synthetic tenant: set UZCURE_FLOW_WRITES=1 together with the patient's own
 * credentials (UZCURE_TEST_PATIENT_PHONE / _PASSWORD) and the numeric
 * UZCURE_FLOW_PATIENT_ID of that same patient, assigned to the doctor that
 * signs in. Every message carries an "O1 FLOW-004 <run id>" marker so a run's
 * records are identifiable and never mistaken for clinical content.
 *
 * THE GAP. Before this work neither role could send a message from the web: the
 * patient page was a read-only list and the doctor had no conversation view,
 * although the API (messages.py) supports both directions.
 *
 * What is proven, per the ledger's action contract (control → authorised
 * request → response → persisted outcome → every projection):
 *   1. doctor Send → one POST /messages/send?patient_id=… → 200 with an id;
 *      a fast double activation still produces exactly one POST;
 *   2. the patient's conversation shows that message exactly once, from its
 *      doctor, in the one conversation with that doctor;
 *   3. patient reply → one POST /messages/my/send → the doctor's thread shows it
 *      exactly once, and the conversation row counted it unread before opening;
 *   4. the doctor's own message reads "Read …" only after the patient opened the
 *      conversation (server `read_at`), which is a read receipt, not a clinical
 *      acknowledgement: nothing on either page offers or implies "resolved".
 */
const writesEnabled = process.env.UZCURE_FLOW_WRITES === "1";
const patientId = Number(process.env.UZCURE_FLOW_PATIENT_ID ?? "0");

async function sendThroughComposer(page: Page, text: string, endpoint: RegExp): Promise<{ response: Response; posts: number }> {
  let posts = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && endpoint.test(request.url())) posts += 1;
  });
  const box = page.locator("main [data-message-input]");
  await box.fill(text);
  const responsePromise = page.waitForResponse((r) => r.request().method() === "POST" && endpoint.test(r.url()));
  const send = page.locator("main [data-message-composer]").getByRole("button", { name: /^(Send|Sending…)$/ });
  // Two activations in the same tick: the second must not produce a second POST.
  await send.evaluate((button: HTMLButtonElement) => {
    button.click();
    button.click();
  });
  const response = await responsePromise;
  await expect(box).toHaveValue("");
  return { response, posts };
}

test.describe("FLOW-004 doctor ↔ patient messaging", () => {
  test.skip(!writesEnabled || !patientId, "writes a real message: needs UZCURE_FLOW_WRITES=1 and a synthetic UZCURE_FLOW_PATIENT_ID");

  test("one doctor message → one patient view; one reply → one doctor view; read receipt is not resolution", async ({ browser }) => {
    test.setTimeout(120_000);
    const runId = `${Date.now()}`;
    const doctorText = `O1 FLOW-004 ${runId} doctor → patient: please record your knee flexion angle after tomorrow's session and tell me if the swelling behind the knee has increased.`;
    const patientText = `O1 FLOW-004 ${runId} patient → doctor: flexion was about 90 degrees today; the swelling looks the same as yesterday, no new pain at night.`;

    const doctorContext = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
    const patientContext = await workspaceContext(browser, "patient", apiBase, basePath, "en");
    try {
      // 1. Doctor sends from the inbox conversation bound to this patient.
      const doctor = await doctorContext.newPage();
      await doctor.goto(`${basePath}/dashboard/inbox?patient_id=${patientId}`, { waitUntil: "domcontentloaded" });
      await expect(doctor.locator("main [data-message-input]")).toBeVisible({ timeout: 20_000 });
      const sent = await sendThroughComposer(doctor, doctorText, new RegExp(`/messages/send\\?patient_id=${patientId}$`));
      expect(sent.response.status()).toBe(200);
      const stored = await sent.response.json();
      expect(stored.id, "the server returned a stored message id").toBeGreaterThan(0);
      expect(stored.is_mine).toBe(true);
      expect(sent.posts, "a double activation sent two messages").toBe(1);
      await expect(doctor.locator("main [data-message-thread] [data-message]", { hasText: doctorText })).toHaveCount(1);
      await expect(doctor.locator("main [data-message-thread] [data-message]", { hasText: doctorText })).toContainText("Sent, not read yet");

      // 2. Patient: exactly one conversation with this doctor, the message once.
      const patient = await patientContext.newPage();
      const doctorsResponse = patient.waitForResponse((r) => r.url().includes("/messages/my/doctors"));
      await patient.goto(`${basePath}/dashboard/patient-messages`, { waitUntil: "domcontentloaded" });
      const doctors = (await (await doctorsResponse).json()) as Array<{ doctor_id: number }>;
      const doctorIds = doctors.map((row) => row.doctor_id);
      expect(new Set(doctorIds).size, "a doctor appears in more than one conversation").toBe(doctorIds.length);
      await expect(patient.locator("main [data-message-thread] [data-message]", { hasText: doctorText })).toHaveCount(1, { timeout: 20_000 });
      const incoming = patient.locator("main [data-message-thread] [data-message]", { hasText: doctorText });
      await expect(incoming).not.toContainText("You");

      // 3. Patient replies; the doctor's row counts it unread, then the thread shows it once.
      const reply = await sendThroughComposer(patient, patientText, /\/messages\/my\/send\?doctor_id=\d+$/);
      expect(reply.response.status()).toBe(200);
      expect(reply.posts).toBe(1);
      await expect(patient.locator("main [data-message-thread] [data-message]", { hasText: patientText })).toHaveCount(1);

      const listResponse = doctor.waitForResponse((r) => r.url().endsWith("/messages/conversations"));
      await doctor.goto(`${basePath}/dashboard/inbox`, { waitUntil: "domcontentloaded" });
      const conversations = (await (await listResponse).json()) as Array<{ patient_id: number; unread_count: number }>;
      const row = conversations.filter((c) => c.patient_id === patientId);
      expect(row, "the patient must have exactly one conversation row").toHaveLength(1);
      expect(row[0].unread_count).toBeGreaterThanOrEqual(1);

      await doctor.goto(`${basePath}/dashboard/inbox?patient_id=${patientId}`, { waitUntil: "domcontentloaded" });
      await expect(doctor.locator("main [data-message-thread] [data-message]", { hasText: patientText })).toHaveCount(1, { timeout: 20_000 });
      // 4. The patient opened the conversation, so the doctor's message is read — and nothing claims resolution.
      await expect(doctor.locator("main [data-message-thread] [data-message]", { hasText: doctorText })).toContainText(/Read /);
      const threadText = await doctor.locator("main [data-message-thread]").innerText();
      expect(threadText).not.toMatch(/resolved|acknowledged/i);
    } finally {
      await doctorContext.close();
      await patientContext.close();
    }
  });
});
