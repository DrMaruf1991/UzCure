/* EVERY PLAN SECTION CAN BE ADDED TO, EDITED AND DELETED FROM (2026-09-26).
 *
 * Measured on the deployed screen (staging job bc8a5e4d): only exercises could
 * be removed or re-dosed; goals, medicines, interactions, safety alerts and
 * nutrition were read-only, so one wrong safety alert meant regenerating the
 * whole plan.
 *
 * The mock below is stateful the way the server is: POST /edit stores the
 * plan it receives and every later read returns it, so "survives a reload" is
 * tested, not assumed. Selectors are data attributes, so the same assertions
 * run in all four interface languages.
 */
import { expect, test, type Page } from '@playwright/test';

import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Json = Record<string, unknown>;

async function openStatefulPlan(page: Page, lang: string, seed?: (result: Json) => void) {
  const job = planJob() as Json;
  const result = JSON.parse(JSON.stringify(job.result)) as Json;
  seed?.(result);
  const state = { job: { ...job, result, edit_count: 0 } as Json, posts: [] as Json[] };
  await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
  await mockRehabApi(page, { job: state.job });
  // Registered after the fixture's catch-all, so these answer first.
  await page.route(`**/plans/jobs/${PLAN_JOB}`, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(state.job) });
  });
  await page.route('**/plans/jobs/*/edit', async (route) => {
    const body = route.request().postDataJSON() as Json;
    state.posts.push(body);
    const revision = Number(state.job.edit_count) + 1;
    state.job = { ...state.job, result: body.edited_result, edit_count: revision };
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, edit_count: revision, status: 'succeeded' }) });
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
  return state;
}

const lastPlan = (state: { posts: Json[] }) => state.posts.at(-1)?.edited_result as Json;

for (const lang of LANGS) {
  test(`every major section offers Add, and Edit once it has items (${lang})`, async ({ page }) => {
    await openStatefulPlan(page, lang);
    for (const id of ['goals', 'meds', 'interactions', 'safety-alerts', 'reassessment']) {
      await expect(page.locator(`[data-edit-add="${id}"]`), `${id}: Add`).toHaveCount(1);
    }
    for (const id of ['meds', 'safety-alerts']) {
      await expect(page.locator(`[data-edit-toggle="${id}"]`), `${id}: Edit`).toHaveCount(1);
    }
    /* The plan has no home monitoring, clearance, stop criteria, emergency
       action or doctor notes to edit (removed 2026-10-01). */
    for (const id of ['monitoring', 'clearance', 'stops', 'emergency', 'notes']) {
      await expect(page.locator(`[data-section-editor="${id}"], [data-sub-editor="${id}"], [data-edit-add="${id}"]`), `${id}: no editor`).toHaveCount(0);
    }
  });

  test(`a goal added is saved in the structured plan and survives a reload (${lang})`, async ({ page }) => {
    const state = await openStatefulPlan(page, lang);
    await page.locator('[data-edit-add="goals"]').click();
    const form = page.locator('[data-section-form="goals"]');
    await form.locator('textarea[name="text"]').fill('Walk outdoors without a cane within 12 weeks');
    await form.locator('select[name="kind"]').selectOption('functional');
    await form.locator('input[name="measure"]').fill('10-metre walk test ≥ 0.8 m/s');
    await form.locator('button[type="submit"]').click();
    await expect(form).toHaveCount(0);
    expect(lastPlan(state).goals).toEqual([{ text: 'Walk outdoors without a cane within 12 weeks', kind: 'functional', measure: '10-metre walk test ≥ 0.8 m/s' }]);
    expect(state.posts.at(-1)?.expected_edit_count, 'the edit quotes the revision it was made on').toBe(0);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    await expect(page.locator('[data-section-items="goals"]')).toContainText('Walk outdoors without a cane within 12 weeks');
  });
}

test('a safety alert is edited in place, at its own index, and keeps its identity', async ({ page }) => {
  const state = await openStatefulPlan(page, 'en');
  const alerts = (JSON.parse(JSON.stringify((planJob() as Json).result)) as Json).safety_alerts as Json[];
  await page.locator('[data-edit-toggle="safety-alerts"]').click();
  await page.locator('[data-edit-item="safety-alerts"]').first().click();
  const form = page.locator('[data-section-form="safety-alerts"]');
  await form.locator('input[name="alert"]').fill('Documented near-fall on day 12; supervise transfers');
  await form.locator('button[type="submit"]').click();
  await expect(form).toHaveCount(0);
  const saved = lastPlan(state).safety_alerts as Json[];
  expect(saved).toHaveLength(alerts.length);
  expect(saved[0]).toMatchObject({ ...alerts[0], alert: 'Documented near-fall on day 12; supervise transfers' });
});

test('a delete names the item, Go back keeps it, Delete removes exactly it', async ({ page }) => {
  const state = await openStatefulPlan(page, 'en');
  const meds = ((planJob() as Json).result as Json).medication_schedule as Json[];
  await page.locator('[data-edit-toggle="meds"]').click();
  await page.locator('[data-delete-item="meds"]').first().click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText(String(meds[0].medication));
  await dialog.getByRole('button', { name: 'Go back' }).click();
  expect(state.posts, 'going back sends nothing').toHaveLength(0);
  await expect(page.locator('[data-section-item="meds"]')).toHaveCount(meds.length);
  await page.locator('[data-delete-item="meds"]').first().click();
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click();
  await expect(page.locator('[data-section-item="meds"]')).toHaveCount(meds.length - 1);
  expect((lastPlan(state).medication_schedule as Json[]).map((m) => m.medication)).toEqual(meds.slice(1).map((m) => m.medication));
});

test('Cancel restores the item and sends nothing', async ({ page }) => {
  const state = await openStatefulPlan(page, 'en');
  await page.locator('[data-edit-toggle="safety-alerts"]').click();
  await page.locator('[data-edit-item="safety-alerts"]').first().click();
  const form = page.locator('[data-section-form="safety-alerts"]');
  const before = await form.locator('input[name="alert"]').inputValue();
  await form.locator('input[name="alert"]').fill('changed but abandoned');
  await form.getByRole('button', { name: 'Cancel' }).click();
  await expect(form).toHaveCount(0);
  await expect(page.locator('[data-section-items="safety-alerts"]')).toContainText(before);
  expect(state.posts).toHaveLength(0);
});

test('a refused save keeps the draft open, says why, and changes nothing', async ({ page }) => {
  const state = await openStatefulPlan(page, 'en');
  await page.route('**/plans/jobs/*/edit', async (route) => {
    await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'This plan was edited a moment ago by another reviewer.' }) });
  });
  await page.locator('[data-edit-add="goals"]').click();
  const form = page.locator('[data-section-form="goals"]');
  await form.locator('textarea[name="text"]').fill('Climb one flight of stairs with a rail');
  await form.locator('button[type="submit"]').click();
  await expect(form.getByRole('alert')).toBeVisible();
  await expect(form).toHaveCount(1);
  await expect(page.locator('[data-section-items="goals"]')).toHaveCount(0);
  expect(state.posts).toHaveLength(0);
});

test('the change history names who changed what, from the server record', async ({ page }) => {
  await openStatefulPlan(page, 'ru', (result) => {
    result.__meta = {
      ...(result.__meta as Json),
      edit_history: [
        { revision: 1, doctor_id: 9, doctor_name: 'Dr Karimova', at: '2026-09-26T09:15:00+00:00', changes: [{ op: 'remove', path: 'safety_alerts.0', before: 'Chest pain' }] },
      ],
    };
  });
  /* Closed by default and mounted only when opened from the plan header's
     history toggle (aabc44cd, 2026-10-02); the section's own collapse button
     the spec used to click is not rendered while it is closed. */
  await page.locator('[data-plan-history-toggle]').click();
  const entry = page.locator('[data-history-entry]');
  await expect(entry).toContainText('Dr Karimova');
  await expect(entry).toContainText('Chest pain');
  await expect(entry).toContainText('Удалено');
});
