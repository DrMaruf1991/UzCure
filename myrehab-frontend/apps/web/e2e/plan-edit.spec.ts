/* Edits start from complete, signed current server reads. Every successful
 * readback below is an actual Edit response and whole successor GET; legacy
 * missing-review records remain negative inputs in their original fixtures. */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { PLAN_JOB, mockRehabApi } from './fixtures/rehab-generation';
import { browserJob, browserEditExchange, browserExtraEdit, browserDecisionExchange } from './fixtures/browser-variants';
import type { JobRecord } from '../src/lib/job-contract';
import en from '../src/locales/en.json';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const firstPath = 'phases.0.exercises.0';
const rowAt = (page: Page, path = firstPath) => page.locator(`[data-exercise-row][data-exercise-path="${path}"]`);

async function openPlan(page: Page, job: JobRecord = browserJob()) {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job });
  await page.route('**/plans/jobs/**', route => {
    if (new URL(route.request().url()).pathname.endsWith(`/plans/jobs/${job.job_id}`) && route.request().method() === 'GET')
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) });
    return route.fallback();
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
}
async function editExercise(page: Page, row: Locator) {
  await row.locator('[data-exercise-menu]').click();
  await page.getByRole('menuitem', { name: 'Edit exercise', exact: true }).click();
}
async function revision(page: Page) {
  return JSON.parse(await page.getByTestId('plan-workspace').getAttribute('data-review-condition') ?? 'null')?.revision;
}
async function fillCapturedDose(row: Locator) {
  await row.locator('input[name="sets"]').fill('4');
  await row.locator('input[name="reps"]').fill('10');
  await row.locator('input[name="days_per_week"]').fill('5');
  await row.locator('input[name="stop_if_pain_exceeds"]').fill('3');
}

async function serveCapturedEdit(page: Page, captured: ReturnType<typeof browserExtraEdit>, onRequest: (body: Record<string, unknown>) => void) {
  let edited = false;
  await page.route('**/plans/jobs/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith(`/plans/jobs/${captured.job.job_id}/edit`) && route.request().method() === 'POST') {
      onRequest(route.request().postDataJSON()); edited = true;
      return route.fulfill({ status: captured.response.status, contentType: 'application/json', body: JSON.stringify(captured.response.body) });
    }
    if (edited && path.endsWith(`/plans/jobs/${captured.job.job_id}`) && route.request().method() === 'GET')
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(captured.editedJob) });
    return route.fallback();
  });
}

test('"ease off when" is counted on the guidance bar and readable one click away', async ({ page }) => {
  await openPlan(page);
  const row = rowAt(page);
  const guide = row.locator('[data-guide-field="regression"]').filter({ hasText: 'Use arm support if the knee gives way' });
  await expect(row.locator('[data-exercise-guidance]'), 'closed guidance is not mounted').toHaveCount(0);
  if (await row.locator('[data-guide-toggle]').getAttribute('aria-expanded') !== 'true') await row.locator('[data-guide-toggle]').click();
  await expect(guide, 'the exact supplied safety instruction is readable when opened').toBeVisible();
});

test('a dose edit travels through the edit endpoint and the real server revision wins', async ({ page }) => {
  const captured = browserEditExchange();
  let edited: Record<string, unknown> | null = null;
  let readBacks = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await openPlan(page, captured.job);
  await page.route('**/plans/jobs/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/edit') && route.request().method() === 'POST') {
      edited = route.request().postDataJSON();
      return route.fulfill({ status: captured.response.status, contentType: 'application/json', body: JSON.stringify(captured.response.body) });
    }
    if (edited && path.endsWith(`/plans/jobs/${PLAN_JOB}`) && route.request().method() === 'GET') {
      readBacks++;
      await held;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(captured.editedJob) });
    }
    return route.fallback();
  });
  try {
    const row = rowAt(page);
    await editExercise(page, row);
    await fillCapturedDose(row);
    await row.getByRole('button', { name: 'Save exercise', exact: true }).click();
    await expect.poll(() => edited).not.toBeNull();
    const request = edited as unknown as { edited_result: { phases: Array<{ exercises: Array<Record<string, unknown>> }>; safety_alerts: unknown[]; drug_interactions: unknown[] }; expected_edit_count: number };
    expect(request.expected_edit_count).toBe(0);
    const exercise = request.edited_result.phases[0].exercises[0];
    expect([exercise.sets, exercise.reps, exercise.days_per_week, exercise.stop_if_pain_exceeds]).toEqual([4, 10, 5, 3]);
    expect(Array.isArray(request.edited_result.drug_interactions)).toBe(true);
    expect(Array.isArray(request.edited_result.safety_alerts)).toBe(true);
    expect(JSON.stringify(request)).not.toContain('dose_applicability');
    await expect.poll(() => readBacks).toBeGreaterThan(0);
    await expect(page.locator('[data-revision-readback]')).toBeVisible();
    await expect(page.locator('[data-testid="approve-activate"]:enabled')).toHaveCount(0);
    release();
    await expect.poll(() => revision(page)).toBe(1);
    await expect(page.locator('[data-revision-readback]')).toHaveCount(0);
    await expect(row.locator('[data-exercise-dose]')).toContainText('4 × 10');
    await expect(page.getByTestId('approve-activate')).toBeEnabled();
  } finally { release(); }
});

test('a rejected dose (out of range) never leaves the browser', async ({ page }) => {
  let calls = 0;
  await openPlan(page);
  await page.route('**/plans/jobs/*/edit', route => { calls++; return route.fulfill({ status: 500, body: '{}' }); });
  const row = rowAt(page);
  await editExercise(page, row);
  await row.locator('input[name="days_per_week"]').fill('9');
  await row.getByRole('button', { name: 'Save exercise', exact: true }).click();
  await expect(row.getByRole('alert')).toContainText('Check the highlighted entries');
  await expect(row.locator('input[name="days_per_week"]')).toHaveAttribute('aria-invalid', 'true');
  await expect(row.locator('input[name="days_per_week"]')).toHaveValue('9');
  expect(calls).toBe(0);
});

test('an edit reply without a revision withholds approval until the actual record is read back', async ({ page }) => {
  const captured = browserEditExchange();
  let edited = false;
  let reads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await openPlan(page, captured.job);
  await page.route('**/plans/jobs/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/edit') && route.request().method() === 'POST') {
      edited = true;
      // Deliberately incomplete reply: the client must obtain the real revision.
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, status: 'succeeded' }) });
    }
    if (edited && path.endsWith(`/plans/jobs/${PLAN_JOB}`) && route.request().method() === 'GET') {
      reads++; await held;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(captured.editedJob) });
    }
    return route.fallback();
  });
  try {
    const row = rowAt(page);
    await editExercise(page, row);
    await fillCapturedDose(row);
    await row.getByRole('button', { name: 'Save exercise', exact: true }).click();
    await expect.poll(() => reads).toBeGreaterThan(0);
    await expect(page.getByTestId('approve-activate')).toBeDisabled();
    await expect(page.locator('[data-revision-readback]')).toBeVisible();
    release();
    await expect.poll(() => revision(page)).toBe(1);
    await expect(page.getByTestId('approve-activate')).toBeEnabled();
    await expect(row.locator('[data-exercise-dose]')).toContainText('4 × 10');
  } finally { release(); }
});

test('clinical text carries the plan language; interface labels do not', async ({ page }) => {
  await openPlan(page, browserJob('russian_job'));
  const tagged = page.locator('[data-screen="plan"] [lang="ru"]');
  await expect(tagged.first()).toBeVisible();
  expect(await tagged.count(), 'clinical fragments must be marked').toBeGreaterThan(20);
  await expect(page.locator('[data-exercise-name] [lang="ru"]').first()).toContainText('Вставание со стула');
  const headerLang = await page.locator('[data-exercise-table] [data-exercise-col]').first().evaluate(el => el.closest('[lang]')?.getAttribute('lang') ?? null);
  expect(headerLang).not.toBe('ru');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
});

for (const stale of [true, false]) {
  test(`a refused edit (409) ${stale ? 'on a newer revision names both revisions' : 'on the same revision is not called stale'}, and the local dose is not kept`, async ({ page }) => {
    const captured = browserEditExchange();
    await openPlan(page, captured.job);
    await page.route('**/plans/jobs/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/edit') && route.request().method() === 'POST')
        return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'JOB_NOT_APPROVABLE', message: 'Server words the screen must not parse.' }) });
      if (path.endsWith(`/plans/jobs/${PLAN_JOB}`) && route.request().method() === 'GET')
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(stale ? captured.editedJob : captured.job) });
      return route.fallback();
    });
    const row = rowAt(page);
    await expect(row).toContainText('3 × 8');
    await editExercise(page, row);
    await row.locator('input[name="sets"]').fill('9');
    await row.getByRole('button', { name: 'Save exercise', exact: true }).click();
    const alert = page.getByRole('alert').filter({ hasText: stale ? 'edited after you opened it (revision 1; you edited revision 0)' : 'This change was not saved' });
    await expect(alert).toBeVisible();
    await expect(page.getByRole('alert').filter({ hasText: stale ? 'This change was not saved' : 'edited after you opened it' })).toHaveCount(0);
    await expect(page.getByRole('alert').filter({ hasText: 'cannot be approved' })).toHaveCount(0);
    await expect(page.locator('main')).not.toContainText('Server words');
    const form = row.locator('[data-dose-form]');
    await expect(form).toBeVisible();
    await expect(form.locator('input[name="sets"]')).toHaveValue('9');
    await form.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(form).toHaveCount(0);
    // A refused save only reads the current revision to explain the conflict;
    // its Reload instruction has not yet replaced the reviewed document.
    await expect(row).toContainText('3 × 8');
    expect(await revision(page)).toBe(0);
    await expect(row).not.toContainText(/\b9\s*(sets|×)/);
    if (stale) {
      await page.reload({ waitUntil: 'domcontentloaded' });
      await expect.poll(() => revision(page)).toBe(1);
      await expect(row).toContainText('4 × 10');
    }
  });
}

test('an open prescription editor withholds approval and printing until cancelled', async ({ page }) => {
  await openPlan(page);
  const approve = page.getByTestId('approve-activate');
  await expect(approve).toBeEnabled();
  const row = rowAt(page);
  await editExercise(page, row);
  await expect(page.locator('#approve-blocked-editing')).toContainText('1 prescription edit is still open');
  await expect(approve).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Print', exact: true })).toBeDisabled();
  await row.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(page.locator('#approve-blocked-editing')).toHaveCount(0);
  await expect(approve).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Print', exact: true })).toBeEnabled();
});

test('a genuinely required missing day count is entered in its frequency cell; optional rest is not a gap', async ({ page }) => {
  const captured = browserExtraEdit('required_days_gap');
  let sent: Record<string, unknown> | null = null;
  await openPlan(page, captured.job);
  await serveCapturedEdit(page, captured, body => { sent = body; });
  const row = rowAt(page, 'phases.0.exercises.2');
  const semantics = captured.job.review?.exercises.find(exercise => exercise.path === 'phases.0.exercises.2');
  expect(semantics?.dose.days_per_week?.state).toBe('missing');
  expect(semantics?.dose.rest_seconds?.state).toBe('not_stated_ok');
  await expect(page.getByTestId('approve-activate')).toBeDisabled();
  const days = row.getByRole('textbox', { name: 'Days a week', exact: true });
  await expect(days).toBeVisible();
  await expect(row.locator('input[name="rest_seconds"]')).toHaveCount(0);
  await days.fill('7');
  await days.press('Enter');
  await expect.poll(() => sent).not.toBeNull();
  expect(JSON.stringify(sent)).not.toContain('dose_applicability');
  await expect.poll(() => revision(page)).toBe(1);
  await expect(row.locator('[data-exercise-days]')).toContainText('7');
  await expect(days).toHaveCount(0);
  await expect(page.getByTestId('approve-activate')).toBeEnabled();
});

test('the whole prescription is editable and the actual server readback retains all five changes', async ({ page }) => {
  const captured = browserExtraEdit('whole_prescription');
  let sent: Record<string, unknown> | null = null;
  await openPlan(page, captured.job);
  await serveCapturedEdit(page, captured, body => { sent = body; });
  const row = rowAt(page);
  await editExercise(page, row);
  await row.locator('select[name="laterality"]').selectOption('left');
  await row.locator('select[name="assistance_level"]').selectOption('supervised');
  await row.locator('select[name="weight_bearing"]').selectOption('PWB');
  await row.locator('textarea[name="instructions"]').fill('Stand from the chair without using the hands.');
  await row.locator('textarea[name="precautions"]').fill('A chair behind at all times.');
  await row.getByRole('button', { name: 'Save exercise', exact: true }).click();
  await expect.poll(() => sent).not.toBeNull();
  const prescription = (sent as unknown as { edited_result: { phases: Array<{ exercises: Array<Record<string, unknown>> }> } }).edited_result.phases[0].exercises[0];
  expect([prescription.laterality, prescription.assistance_level, prescription.weight_bearing, prescription.instructions, prescription.precautions])
    .toEqual(['left', 'supervised', 'PWB', 'Stand from the chair without using the hands.', 'A chair behind at all times.']);
  await expect.poll(() => revision(page)).toBe(1);
  await row.locator('[data-guide-toggle]').click();
  await expect(row).toContainText('Stand from the chair without using the hands.');
  await expect(row).toContainText('A chair behind at all times.');
});

test('an exercise can be moved within its phase and the actual stored order wins', async ({ page }) => {
  const captured = browserExtraEdit('move_first_exercise');
  let sent: Record<string, unknown> | null = null;
  await openPlan(page, captured.job);
  await serveCapturedEdit(page, captured, body => { sent = body; });
  await rowAt(page).locator('[data-exercise-menu]').click();
  await expect(page.getByRole('menuitem', { name: 'Move up', exact: true })).toHaveCount(0);
  await page.getByRole('menuitem', { name: 'Move down', exact: true }).click();
  await expect.poll(() => sent).not.toBeNull();
  const exercises = (sent as unknown as { edited_result: { phases: Array<{ exercises: Array<{ name: string }> }> } }).edited_result.phases[0].exercises;
  expect(exercises[1].name).toBe('Sit-to-stand from a raised chair');
  expect(exercises[0].name).toBe('Weight shift in standing at the kitchen counter');
  await expect.poll(() => revision(page)).toBe(1);
  await expect(rowAt(page, 'phases.0.exercises.1').locator('[data-exercise-name]')).toContainText('Sit-to-stand from a raised chair');
});

test('the actual approval owner refuses Stop and accepts the submitted Acknowledge decision', async ({ page }) => {
  const captured = browserDecisionExchange();
  await openPlan(page, captured.job);
  await page.locator('[data-plan-safety-toggle]').click();
  const finding = page.locator('[data-decision-for="f-decide-1"]');
  const approve = page.getByTestId('approve-activate');
  await expect(finding).toBeVisible();
  await expect(approve).toBeEnabled();
  await page.locator('#plan-approve-form').getByLabel('Note (optional)', { exact: true }).fill('Reviewed synthetic finding fixture.');
  let sent: Record<string, unknown> | null = null;
  await page.route('**/approve-activate', route => {
    sent = route.request().postDataJSON();
    const stopped = (sent?.finding_dispositions as Array<{ disposition: string }>).some(finding => finding.disposition === 'stopped');
    const response = stopped ? captured.stop.response : captured.response;
    return route.fulfill({ status: response.status, contentType: 'application/json', body: JSON.stringify(response.body) });
  });
  await finding.getByLabel('Stop', { exact: true }).check();
  await expect(finding.locator('[data-finding-stop]')).toBeVisible();
  await approve.click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => sent).toEqual(captured.stop.request);
  await expect(page.locator('#plan-review-message')).toContainText(en.planRefusal_FINDING_STOPPED);
  await expect(page.getByTestId('activation-receipt')).toHaveCount(0);
  expect(captured.stop.response.body.reason).toBe('FINDING_STOPPED');
  await finding.getByLabel('Acknowledge', { exact: true }).check();
  await finding.getByLabel('Note (optional)', { exact: true }).fill('Supervision arranged with the ward physio.');
  await expect(approve).toBeEnabled();
  await approve.click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => sent).toEqual(captured.request);
  await expect(page.getByTestId('activation-receipt')).toBeVisible();
});

test('a note alone never decides a current server finding; the explicit radio does', async ({ page }) => {
  const captured = browserDecisionExchange();
  await openPlan(page, captured.job);
  await page.locator('[data-plan-safety-toggle]').click();
  const finding = page.locator('[data-decision-for="f-decide-1"]');
  await finding.getByLabel('Note (optional)', { exact: true }).fill('thinking');
  await finding.getByLabel('Note (optional)', { exact: true }).fill('');
  await expect(finding.locator('input[type="radio"]:checked')).toHaveCount(0);
  expect(captured.job.review?.readiness.approvable).toBe(false);
  await expect(page.locator('[data-plan-review-queue]')).toHaveAttribute('data-review-decisions', '1');
  await expect(page.locator('[data-review-task-decision]')).toContainText('No decision recorded');
});

test('an unbound historical clamp never attaches to an unrelated exercise before or after a real move', async ({ page }) => {
  const captured = browserExtraEdit('move_first_exercise');
  let sent: Record<string, unknown> | null = null;
  await openPlan(page, captured.job);
  await serveCapturedEdit(page, captured, body => { sent = body; });
  // OCC_DRESSING_008 belongs to none of this source's actual registry rows.
  expect(captured.job.review?.exercises.every(exercise => exercise.registry_id !== 'OCC_DRESSING_008')).toBe(true);
  await expect(page.locator('[data-exercise-adjusted-mark]')).toHaveCount(0);
  await rowAt(page).locator('[data-exercise-menu]').click();
  await page.getByRole('menuitem', { name: 'Move down', exact: true }).click();
  await expect.poll(() => sent).not.toBeNull();
  await expect.poll(() => revision(page)).toBe(1);
  await expect(page.locator('[data-exercise-adjusted-mark]')).toHaveCount(0);
});

test('optional media source suggestions do not invent safety decisions or raw escalation codes', async ({ page }) => {
  const job = browserJob();
  expect(job.review?.counts.blocking).toBe(0);
  expect(job.escalation_reasons).toEqual([]);
  await openPlan(page, job);
  await page.locator('[data-plan-safety-toggle]').click();
  await expect(page.locator('[data-plan-review-queue]')).toHaveAttribute('data-review-decisions', '0');
  await expect(page.locator('main')).not.toContainText(/clinical_gaps_disclosed|case_claim_not_independently_entailed|invented_without_video/);
  await expect(page.getByTestId('approve-activate')).toBeEnabled();
});
