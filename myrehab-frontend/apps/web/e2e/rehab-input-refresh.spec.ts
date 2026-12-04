import { expect, test, type Page } from '@playwright/test';
import { API_GLOB } from './support/local-api';

/**
 * A refresh lands the doctor back on the case they were writing.
 *
 * Both halves of "where they were" used to be lost. The selected patient lived
 * only in component state, so F5 returned an empty screen even though the
 * doctor had chosen someone; and the case history — minutes of typing — lived
 * only in component state too, so it went with it. The old load-failure retry
 * made that worse by calling location.reload(), which discarded the draft as
 * part of recovering from a failed fetch.
 *
 * The patient now travels in the URL and the unsent draft in sessionStorage,
 * bound to that patient id. The binding is the safety property: a draft written
 * for patient 42 must never be restored under patient 43, which is the same
 * rule the in-memory patient-change reset enforces.
 *
 * sessionStorage rather than localStorage: this is decrypted clinical text on a
 * screen a clinic shares, so it survives a refresh and not the tab.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

// At least 20 words: the case history is 20 to 900 words (a2d0b065).
const CASE =
  'Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs; walks 20 m with a frame, one near-fall last week, goal: climb the home stairs safely.';

async function mockIntake(page: Page) {
  await page.route(API_GLOB, async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, '');
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context')
      return json({
        role: 'doctor',
        user_id: 1,
        display_name: 'Dr Preview',
        current_clinic_slug: 'qa',
        workspace_read_only: false
      });
    if (path === '/doctor-patient/my')
      return json([
        { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' },
        { patient_id: 43, name: 'Malika Saidova', diagnosis: 'Total knee replacement recovery' }
      ]);
    if (path === '/plans/jobs') return json({ items: [] });
    return route.fulfill({ status: 404, body: '{}' });
  });
}

test('a refresh keeps the patient and the case history', async ({ page }) => {
  await mockIntake(page);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);

  // The patient is in the URL, so the address itself is the deep link back.
  await expect.poll(() => new URL(page.url()).searchParams.get('patient_id')).toBe('42');
  // The draft is written on a 400ms timer rather than on every keystroke.
  await expect
    .poll(() => page.evaluate(() => window.sessionStorage.getItem('uzcure.intakeDraft')))
    .toContain('gait instability');

  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByText('For Dilshod Karimov · ID 42', { exact: true })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Case history', exact: true })).toHaveValue(CASE);
  await expect(
    page.getByText('An unsent case history for this patient was restored in this tab.')
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeEnabled();
});

test('a draft written for one patient is never restored under another', async ({ page }) => {
  await mockIntake(page);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);
  await expect
    .poll(() => page.evaluate(() => window.sessionStorage.getItem('uzcure.intakeDraft')))
    .toContain('gait instability');

  // Arrive at the same screen for a DIFFERENT patient, with 42's draft still in
  // this tab's storage.
  await page.goto(`${basePath}/dashboard/composer?patient_id=43`, {
    waitUntil: 'domcontentloaded'
  });

  await expect(page.getByText('For Malika Saidova · ID 43', { exact: true })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Case history', exact: true })).toHaveValue('');
  await expect(
    page.getByText('An unsent case history for this patient was restored in this tab.')
  ).toHaveCount(0);
});

/**
 * A SUBMITTED CASE IS NOT AN UNSENT DRAFT.
 *
 * The draft is written on a 400ms timer rather than on every keystroke, and a
 * doctor who types and presses Generate inside that window leaves a pending
 * write behind. `submittedRef` was read on the way INTO the effect, which
 * cancels nothing: setting a ref changes no dependency, so the effect does not
 * re-run on submit and its cleanup never gets the chance to clear the handle.
 * The race was closed only incidentally, by unmount beating the timer during
 * router.push. When the timer won, the just-sent case was rewritten to
 * sessionStorage and the screen later told the doctor "An unsent case history
 * for this patient was restored in this tab." about work that had been sent —
 * a false statement about clinical work, which is the class of defect this
 * screen's whole draft mechanism was added to remove.
 *
 * The navigation away is held here so the component is still mounted when the
 * timer fires. That is not an artificial condition: on a slow route transition
 * it is what actually happens.
 */
test('a case sent inside the draft window is kept for the same patient until a plan exists', async ({ page }) => {
  await mockIntake(page);
  await page.route(API_GLOB, async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, '');
    if (path === '/plans/jobs' && route.request().method() === 'POST')
      return route.fulfill({
        status: 202,
        contentType: 'application/json',
        body: JSON.stringify({ job_id: 'draftraceaccepted01', status: 'queued' })
      });
    return route.fallback();
  });
  // Hold the route transition the successful submit pushes to.
  await page.route('**/dashboard/composer?**', async (route) => {
    if (route.request().url().includes('job_id=')) {
      await new Promise((resolve) => setTimeout(resolve, 4000));
    }
    await route.continue();
  });

  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);
  // Inside the 400ms window, which is the whole point.
  await page.getByRole('button', { name: 'Generate rehabilitation plan' }).click();

  // Well past the timer, with the screen still mounted behind the held push.
  await page.waitForTimeout(2000);
  /* THE SUBMITTED CASE IS KEPT, DELIBERATELY. A held or failed run sends the
     doctor back to this screen for the same patient, and the case must be
     there to revise (owner, 2026-09-05: the return path met an empty form).
     The plan screen clears it the moment a plan exists for this patient. The
     race the draft timer opens is still closed: nothing is written that
     differs from what was sent. */
  const kept = await page.evaluate(() => window.sessionStorage.getItem('uzcure.intakeDraft'));
  expect(kept, 'the submitted case must stay available for a held run').not.toBeNull();
  const draft = JSON.parse(kept ?? '{}') as { patientId?: number; history?: string };
  expect(draft.patientId).toBe(42);
  expect(draft.history).toBe(CASE);
});
