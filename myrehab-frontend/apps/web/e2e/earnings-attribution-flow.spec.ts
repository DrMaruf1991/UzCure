/* FLOW-011 / PRODUCT-005 / ADD-EARN-001 on the local stack: a sandbox subscription
 * payment and its refund, attributed to a synthetic O4 doctor, read back by the
 * doctor (inside /dashboard/audit) and by the system administrator (on
 * /dashboard/admin-analytics), with the same values the ledger holds.
 *
 * Writes go through POST /api/internal/subscriptions/reward-calc on the loopback
 * API only (admin-authenticated sandbox hook; no payment processor is involved).
 * The oracle is the API: every value asserted on screen is the string the API
 * returned, never a number this test or the page computed. */
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const loopback = (url: string) => ["127.0.0.1", "localhost", "[::1]"].includes(new URL(url).hostname);
if (!loopback(apiBase) || (process.env.PLAYWRIGHT_BASE_URL && !loopback(process.env.PLAYWRIGHT_BASE_URL))) {
  throw new Error(`earnings-attribution-flow writes ledger rows and runs against a loopback stack only; API ${apiBase}`);
}

const SYSTEM_ADMIN = { phone: process.env.UZCURE_TEST_SYSTEM_ADMIN_PHONE ?? "+998901234506", password: process.env.UZCURE_TEST_SYSTEM_ADMIN_PASSWORD ?? "" };
const CLINIC_ADMIN = { phone: process.env.UZCURE_TEST_CLINIC_ADMIN_PHONE ?? "+998901234501", password: process.env.UZCURE_TEST_CLINIC_ADMIN_PASSWORD ?? "" };
/* The synthetic O4 neurologist created, accepted and verified earlier on this stack. */
const O4_DOCTOR = { phone: process.env.UZCURE_TEST_O4_DOCTOR_PHONE ?? "+998907740401", password: process.env.UZCURE_TEST_O4_DOCTOR_PASSWORD ?? "", userId: 8 };

let stackIsLive = false;
test.beforeAll(async ({ request }) => {
  stackIsLive = await request.get(`${new URL(apiBase).origin}/health/live`, { timeout: 5_000 }).then((r) => r.ok(), () => false);
});

async function signIn(browser: Browser, phone: string, password: string, locale = "en"): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage();
  await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
  const status = await page.evaluate(async ({ apiBase, phone, password, locale }) => {
    const response = await fetch(`${apiBase}/auth/login`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ phone, password }) });
    if (response.ok) {
      const body = (await response.json()) as { csrf_token?: string; current_clinic_slug?: string };
      if (body.csrf_token) sessionStorage.setItem("uzcure.csrfToken", body.csrf_token);
      if (body.current_clinic_slug) localStorage.setItem("uzcure.currentClinicSlug", body.current_clinic_slug);
      localStorage.setItem("uzcure.lang", locale);
    }
    return response.status;
  }, { apiBase, phone, password, locale });
  expect(status, `password sign-in for ${phone}`).toBe(200);
  return { context, page };
}

async function call(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(async ({ apiBase, method, path, body }) => {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": sessionStorage.getItem("uzcure.csrfToken") ?? "" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    let json: unknown = null;
    try { json = JSON.parse(text); } catch { json = text; }
    return { status: response.status, json };
  }, { apiBase, method, path, body });
}

type Audit = {
  audit_status: string;
  currency: string;
  total_attributed: string;
  buckets: Record<string, { amount: string; count: number }>;
  ledger_rows: { id: number; subscription_reference: string; event_type: string; calculated_reward_amount: string; gross_subscription_amount: string; currency: string }[];
};

test("a sandbox payment and refund show the same attributed values to the doctor and the system administrator", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  test.setTimeout(180_000);
  const suffix = String(Date.now()).slice(-7);
  const reference = `O4-SANDBOX-SUB-${suffix}`;

  /* A synthetic patient assigned to the O4 doctor, so the attribution has a doctor. */
  const clinicAdmin = await signIn(browser, CLINIC_ADMIN.phone, CLINIC_ADMIN.password);
  const patient = await call(clinicAdmin.page, "POST", "/clinic/patients", {
    full_name: `O4 Gulbahor Tursunova-Ahmedova ${suffix} (sandbox subscription)`,
    diagnosis: "O4 synthetic: post-stroke gait rehabilitation, subscription sandbox",
    doctor_id: O4_DOCTOR.userId,
  });
  expect(patient.status, JSON.stringify(patient.json)).toBe(201);
  const patientId = (patient.json as { id: number }).id;
  await clinicAdmin.context.close();

  const admin = await signIn(browser, SYSTEM_ADMIN.phone, SYSTEM_ADMIN.password);
  const rule = (await call(admin.page, "GET", "/billing-rules/current")).json as { rule: { rate: string } | null };
  expect(rule.rule, "a commission rule is in force on this stack").not.toBeNull();

  const period = { subscription_period_start: "2026-09-01T00:00:00Z", subscription_period_end: "2026-10-01T00:00:00Z" };
  const payment = await call(admin.page, "POST", "/internal/subscriptions/reward-calc", {
    clinic_id: 1, patient_id: patientId, subscription_reference: reference, ...period,
    gross_subscription_amount: "1200000.00", currency: "UZS", plan_type: "individual", event_type: "payment",
  });
  expect(payment.status, JSON.stringify(payment.json)).toBe(200);
  const refund = await call(admin.page, "POST", "/internal/subscriptions/reward-calc", {
    clinic_id: 1, patient_id: patientId, subscription_reference: reference, ...period,
    gross_subscription_amount: "1200000.00", refund_amount: "300000.00", currency: "UZS", plan_type: "individual", event_type: "refund",
  });
  expect(refund.status, JSON.stringify(refund.json)).toBe(200);

  /* The administrator's ledger, as the API holds it. */
  const ledger = (await call(admin.page, "GET", "/admin/rewards/ledger?limit=100")).json as { items: { id: number; subscription_reference: string; event_type: string; calculated_reward_amount: string; currency: string; doctor_id: number }[] };
  const adminRows = ledger.items.filter((row) => row.subscription_reference === reference);
  expect(adminRows.map((row) => row.event_type).sort()).toEqual(["payment", "refund"]);
  for (const row of adminRows) expect(row.doctor_id).toBe(O4_DOCTOR.userId);

  /* The doctor's aggregate, as the API holds it; its rows must be the same rows. */
  const doctor = await signIn(browser, O4_DOCTOR.phone, O4_DOCTOR.password);
  const audit = (await call(doctor.page, "GET", "/doctor/rewards/audit")).json as Audit;
  const doctorRows = audit.ledger_rows.filter((row) => row.subscription_reference === reference);
  expect(doctorRows.map((row) => [row.id, row.calculated_reward_amount]).sort()).toEqual(adminRows.map((row) => [row.id, row.calculated_reward_amount]).sort());

  /* The doctor's screen prints those strings, inside the Audit section. */
  await doctor.page.goto(`${basePath}/dashboard/audit?tab=finance`, { waitUntil: "domcontentloaded" });
  const section = doctor.page.getByTestId("doctor-earnings");
  await expect(section.getByRole("heading", { name: "Subscription earnings" })).toBeVisible();
  await expect(section.getByText(`${audit.total_attributed} ${audit.currency}`).first()).toBeVisible();
  for (const bucket of ["pending", "earned", "payable", "paid", "reversed"]) {
    await expect(section.locator(`tr[data-bucket="${bucket}"]`)).toContainText(`${audit.buckets[bucket].amount} ${audit.currency}`);
  }
  const ledgerRegion = doctor.page.getByTestId("audit-finance-ledger");
  for (const row of doctorRows) {
    await expect(ledgerRegion).toContainText(`${row.calculated_reward_amount} ${row.currency}`);
  }
  await expect(ledgerRegion.getByRole("row", { name: /Refund/ }).first()).toBeVisible();
  expect(await doctor.page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

  /* The administrator's screen prints the same row values and the rule's rate verbatim. */
  await admin.page.goto(`${basePath}/dashboard/admin-analytics`, { waitUntil: "domcontentloaded" });
  const rewards = admin.page.getByTestId("admin-rewards");
  await expect(rewards.getByTestId("rule-rate")).toHaveText(rule.rule!.rate);
  for (const row of adminRows) {
    const rendered = rewards.locator(`tr[data-ledger-id="${row.id}"]`);
    await expect(rendered).toContainText(reference);
    await expect(rendered).toContainText(`${row.calculated_reward_amount} ${row.currency}`);
    await expect(rendered).toContainText(`#${O4_DOCTOR.userId}`);
  }
  expect(await admin.page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

  console.log(`FLOW-011 reference=${reference} patient=${patientId} rows=${adminRows.map((r) => `${r.id}:${r.event_type}:${r.calculated_reward_amount}`).join(",")} total=${audit.total_attributed}`);
  await doctor.context.close();
  await admin.context.close();
});

test("a doctor with no attributed subscription is told so, in every language", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  for (const [locale, sentence] of [
    ["en", "No subscription has been attributed to you in this clinic yet"],
    ["ru", "В этой клинике вам пока не отнесена ни одна подписка"],
    ["uz", "Bu klinikada hali sizga birorta obuna biriktirilmagan"],
    ["uz-Cyrl", "Бу клиникада ҳали сизга бирорта обуна бириктирилмаган"],
  ] as const) {
    const doctor = await signIn(browser, "+998901234567", process.env.UZCURE_TEST_DOCTOR_PASSWORD ?? '', locale);
    const audit = (await call(doctor.page, "GET", "/doctor/rewards/audit")).json as Audit;
    test.skip(audit.audit_status !== "no_data", "the seeded doctor has ledger rows on this stack");
    await doctor.page.goto(`${basePath}/dashboard/audit?tab=finance`, { waitUntil: "domcontentloaded" });
    await expect(doctor.page.getByTestId("doctor-earnings")).toContainText(sentence);
    await expect(doctor.page.getByTestId("doctor-earnings").getByRole("table")).toHaveCount(0);
    await doctor.context.close();
  }
});

test("the audit reopens on the tab the doctor chose", async ({ browser }) => {
  test.skip(!stackIsLive, `no local stack at ${apiBase}`);
  const doctor = await signIn(browser, O4_DOCTOR.phone, O4_DOCTOR.password);
  await doctor.page.goto(`${basePath}/dashboard/audit?tab=finance`, { waitUntil: "domcontentloaded" });
  await expect(doctor.page.getByRole("tab", { name: "Financial & enrollment" })).toHaveAttribute("aria-selected", "true");
  await doctor.page.reload({ waitUntil: "domcontentloaded" });
  await expect(doctor.page.getByRole("tab", { name: "Financial & enrollment" })).toHaveAttribute("aria-selected", "true");
  await expect(doctor.page.getByTestId("doctor-audit-finance")).toBeVisible();
  await doctor.page.getByRole("tab", { name: "Clinical & operational" }).click();
  await expect(doctor.page).not.toHaveURL(/tab=finance/);
  await expect(doctor.page.getByTestId("doctor-audit-clinical")).toBeVisible();
  await doctor.context.close();
});
