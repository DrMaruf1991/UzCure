/* The whole loop on the local stack (A-FE-2; the P3-T7 flow without
 * page.route): a real backend at NEXT_PUBLIC_API_BASE_URL (default
 * http://127.0.0.1:8000/api) in LLM_FIXTURE_MODE. The doctor generates from
 * the composer, answers what the server asks, approves with approve-activate,
 * sees the receipt and Patient 360; the patient's app shows the delivered plan.
 * It drives the test ids P4-T9's production run drives.
 *
 * The stack is P3-T10 Step 1. With no stack this spec skips, except in a release
 * gate run (UZCURE_EVIDENCE_DIR set), where no stack is a failure. A stack that
 * answers and then misbehaves always fails (the rule of
 * progression-real-records.spec.ts). */
import { expect, test, type Browser, type Page } from '@playwright/test';
import { chooseOption } from './support/kit-select';

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8000/api').replace(/\/$/, '');
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const CASE = [
  'Rehabilitation referral. Male, 61, ischaemic stroke in the left middle cerebral artery territory, day 11.',
  'Right-sided weakness: shoulder abduction 3/5, grip 3/5, hip flexion 4/5, ankle dorsiflexion 3/5.',
  'Walks 50 m indoors with a single-point stick and close supervision; two near-falls on turning.',
  'Blood pressure 148/86. Medication: aspirin, atorvastatin, amlodipine, metformin. Goal: independent indoor walking.',
].join(' ');

/* This spec generates, approves and delivers a plan for the door patient, so it
 * runs against this machine only: pointed at a real host it would do all of
 * that to a real patient. */
const loopback = (url: string) => ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(url).hostname);
if (!loopback(apiBase) || (process.env.PLAYWRIGHT_BASE_URL && !loopback(process.env.PLAYWRIGHT_BASE_URL))) {
  throw new Error(`local-stack-rehab runs against a loopback stack only; API ${apiBase}, app ${process.env.PLAYWRIGHT_BASE_URL ?? '(local)'}`);
}

let stackIsLive = false;
test.beforeAll(async ({ request }) => {
  stackIsLive = await request.get(`${new URL(apiBase).origin}/health/live`, { timeout: 5_000 }).then((r) => r.ok(), () => false);
});

/** Signs in through the workspace door from the app's origin, storing what sign-in-form.tsx stores. */
async function door(browser: Browser, role: 'doctor' | 'patient'): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
  const status = await page.evaluate(async ({ apiBase, role }) => {
    const response = await fetch(`${apiBase}/auth/workspace-access`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ role }),
    });
    if (response.ok) {
      const body = (await response.json()) as { current_clinic_slug?: string; csrf_token?: string };
      localStorage.setItem('uzcure.currentClinicSlug', body.current_clinic_slug ?? '');
      sessionStorage.setItem('uzcure.csrfToken', body.csrf_token ?? '');
      localStorage.setItem('uzcure.lang', 'en');
    }
    return response.status;
  }, { apiBase, role });
  expect(status, `the ${role} workspace door (P3-T10 Step 1 maps it)`).toBe(200);
  return page;
}

test('a plan generated, approved and delivered on the local stack reaches the patient', async ({ browser }) => {
  test.skip(!stackIsLive && !process.env.UZCURE_EVIDENCE_DIR, `no local stack at ${apiBase}`);
  expect(stackIsLive, `the local stack at ${apiBase} (P3-T10 Step 1)`).toBe(true);
  test.setTimeout(10 * 60_000);

  const patient = await door(browser, 'patient');
  const patientId = await patient.evaluate(async (apiBase) => {
    const response = await fetch(`${apiBase}/patients/me`, {
      credentials: 'include',
      headers: { 'X-Clinic-Slug': localStorage.getItem('uzcure.currentClinicSlug') ?? '' },
    });
    return response.ok ? ((await response.json()) as { id?: number }).id ?? null : null;
  }, apiBase);
  expect(patientId, 'GET /patients/me names the door patient').toEqual(expect.any(Number));

  const doctor = await door(browser, 'doctor');
  await doctor.goto(`${basePath}/dashboard/composer?patient_id=${patientId}`);
  await expect(doctor.locator('#composer-patient'), 'the door patient is on the door doctor\'s roster').toHaveValue(/Local Stack Patient/, { timeout: 60_000 });
  await chooseOption(doctor.locator('#composer-language'), 'en');
  await doctor.locator('#composer-history').fill(CASE);
  await doctor.getByTestId('composer-generate').click();
  await doctor.getByTestId('plan-workspace').waitFor({ state: 'visible', timeout: 8 * 60_000 });

  for (const accept of await doctor.getByTestId('finding-disposition-accept').all()) await accept.check();
  const withoutVideo = doctor.getByRole('button', { name: 'Accept without video' });
  while (await withoutVideo.count()) await withoutVideo.first().click();
  const acknowledgement = doctor.getByLabel('I reviewed and acknowledge the critical patient-specific safety findings.');
  if (await acknowledgement.count()) await acknowledgement.check();
  await doctor.locator('#approval-note').fill('Reviewed on the local stack.');
  await doctor.getByTestId('approve-activate').click();
  const receipt = doctor.getByTestId('activation-receipt');
  await expect(receipt).toBeVisible({ timeout: 60_000 });
  const planId = (await receipt.getAttribute('data-plan-id')) ?? '';
  expect(planId).toMatch(/^\d+$/);

  await doctor.getByRole('link', { name: 'Open Patient 360' }).click();
  const row = doctor.locator(`#p360-plans tr[data-plan-id="${planId}"]`);
  await expect(row.getByTestId('patient360-delivered')).toBeVisible({ timeout: 60_000 });
  await expect(row.getByTestId('patient360-plan-link')).toHaveAttribute('data-plan-id', planId);

  await patient.goto(`${basePath}/dashboard/patient-plan`);
  await expect(patient.getByTestId('patient-plan')).toHaveAttribute('data-plan-id', planId, { timeout: 60_000 });
});
