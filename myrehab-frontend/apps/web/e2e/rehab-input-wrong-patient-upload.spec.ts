import { expect, test, type Page } from '@playwright/test';
import { API_GLOB, apiPath } from './support/local-api';

/**
 * AN UPLOAD MUST NOT OUTLIVE THE PATIENT IT WAS STARTED FOR.
 *
 * The intake screen's whole job is to make a wrong-patient generation hard, and
 * it resets `history`, `documentId` and the readiness verdict the moment the
 * bound patient changes. That reset covers everything the doctor typed and
 * nothing an upload is still carrying: `POST /plans/upload-document` runs for
 * up to 120 seconds (composer-attachments.tsx passes that timeout explicitly,
 * because extraction is real work on a real file), and its continuation held
 * the callbacks it was handed when the file was chosen.
 *
 * So: bind patient A, attach a discharge summary, switch to patient B while it
 * extracts. The screen clears the case and announces "Patient changed — the
 * case history was cleared so it cannot be submitted for the wrong patient",
 * and then A's extracted clinical text is appended into B's now-empty case,
 * the readiness list flips to "Case history entered" and Generate re-enables.
 *
 * The `document_id` half of that fails closed at the server — backend
 * routes.py:297-314 raises 422 for a document belonging to another patient —
 * but one click on Remove sets `documentId` to null and the TEXT remains, with
 * no server defence at all. The text is the part that drives the plan.
 *
 * No spec exercised the upload path at all before this one.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const SESSION = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false
};

const ROSTER = [
  { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' },
  { patient_id: 43, name: 'Malika Saidova', diagnosis: 'Total knee replacement recovery' }
];

const EMPTY_CHART = {
  medications: [],
  active_medication_count: 0,
  recent_symptoms: [],
  last_symptom: null,
  alerts: [],
  alert_count: 0,
  mdt_owner: null,
  recent_task_executions: []
};

/** Unmistakably patient 42's, so its arrival under 43 is not ambiguous. */
const EXTRACTED =
  'Discharge summary for Dilshod Karimov: left MCA infarct, apixaban 5 mg twice daily, no weight-bearing restriction.';

const CASE_A = 'Post-stroke patient with gait instability and fatigue on stairs.';

async function mockIntake(page: Page, options: { uploadDelayMs: number }) {
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/auth/me') return json({ id: 1, role: 'doctor', full_name: 'Dr Preview' });
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === '/doctor-patient/patient/42/chart') return json({ patient_id: 42, ...EMPTY_CHART });
    if (path === '/doctor-patient/patient/43/chart') return json({ patient_id: 43, ...EMPTY_CHART });
    if (path === '/plans/upload-document') {
      // The window this defect lives in. Real extraction takes seconds to
      // minutes; the doctor changes patient inside it.
      await new Promise((resolve) => setTimeout(resolve, options.uploadDelayMs));
      return json({
        document_id: 9001,
        extracted_text: EXTRACTED,
        extraction_method: 'text',
        file_size: 128
      });
    }
    return route.fulfill({ status: 404, body: '{}' });
  });
}

async function attachFor(page: Page) {
  await page.locator('[data-composer-upload-kinds] input[type="file"]').first().setInputFiles({
    name: 'discharge-summary.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from(EXTRACTED, 'utf8')
  });
}

test('an extraction that resolves after the patient changed never lands on the new patient', async ({
  page
}) => {
  await mockIntake(page, { uploadDelayMs: 2500 });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE_A);

  const uploaded = page.waitForResponse((response) =>
    response.url().includes('/plans/upload-document')
  );
  await attachFor(page);
  // The attachment is acknowledged: the documents status line counts it and
  // the open list names it (the rebuilt intake, 8c863cd1: the Align UI
  // FileUpload list, no disclosure since then).
  await expect(page.locator('[data-composer-uploads] [data-composer-uploads-status]')).toContainText('(1)');
  await expect(page.locator('[data-upload-name]')).toHaveText('discharge-summary.txt');

  // Switch patient while the extraction is still running.
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('Malika Saidova');
  await expect(page.getByTestId('composer-generate')).toHaveAccessibleDescription(/For Malika Saidova\s+· ID 43/);
  await expect(
    page.getByText(
      'Patient changed — the case history was cleared so it cannot be submitted for the wrong patient.'
    )
  ).toBeVisible();

  await uploaded;
  // The append is a synchronous continuation of that response; a second is
  // several orders of magnitude more than it needs.
  await page.waitForTimeout(1000);

  expect(await page.getByRole('textbox', { name: 'Case history', exact: true }).inputValue()).toBe('');
  await expect(page.getByText(EXTRACTED)).toHaveCount(0);
  // The readiness list is the screen's own account of what it holds; it must
  // not report a document belonging to the previous patient either.
  await expect(page.getByText('Documents attached', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeDisabled();
});

/* FE-2: a document is sent once, as its own source (lib/attached-documents);
   its text is read in its row and is never appended to the case history. */
test('an extraction for the patient still bound is attached as its own source, shown in its row', async ({ page }) => {
  await mockIntake(page, { uploadDelayMs: 300 });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE_A);

  await attachFor(page);

  // The other direction of the same guard: it drops a stale result and nothing
  // else. Without this, "never lands" would be satisfiable by never attaching.
  await expect(page.locator('[data-upload-text]')).toContainText(EXTRACTED.slice(0, 40));
  await expect(page.getByRole('textbox', { name: 'Case history', exact: true })).toHaveValue(CASE_A);
  await expect(page.getByText('Documents attached', { exact: true })).toBeVisible();
});
