/* EDIT_TEXT_WRONG_SCRIPT is a one-click fix, inside the editor whose own save was refused (2026-11-02). "Save as <language>"
   runs THAT editor's save again with its CURRENT text and the named sentences declared as that language, so success closes
   the form exactly like a normal save. Cyrillic expected -> the Latin language; Latin expected -> the two Cyrillic ones;
   never English. There is no replayed or stored edit: cancelling, retyping or switching the view can never post a stale body. */
import { expect, test, type Page } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

const MASTER = 'a'.repeat(64);
const GOAL = 'Dorilar ozaro tasir qilmaydi, yuring';

function readyJob(language: 'ru' | 'uz') {
  const copied = structuredClone(planJob().result) as Record<string, unknown>;
  copied.__meta = { ...(copied.__meta as Record<string, unknown>), presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: MASTER, presentation_revision: 'b'.repeat(64),
    requested_language: language, displayed_language: language, requested_view_language: language, requested_state: 'READY', view_state: 'READY',
    authority: 'generated', editable: true, available_languages: ['ru', 'uz', 'uz-cyrl'],
    locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' },
    fallback: null, refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } };
  return planJob({ result: copied, review: syntheticPlanReview(copied, { revision: 3 }), output_language: language, edit_count: 3 });
}

type Posted = { sentence_languages?: Record<string, string>; edited_language: string; expected_master_revision: string; expected_edit_count: number;
  edited_result: { goals: Array<{ text: string }>; phases: Array<{ goal: string; exercises: Array<{ instructions: string }> }> }; registry_selections?: Record<string, string> };

async function open(page: Page, language: 'ru' | 'uz', pathOf: (body: Posted) => string) {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = readyJob(language);
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}?*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) }));
  await page.route(`**/plans/jobs/${PLAN_JOB}/presentations/refresh*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: 'null' }));
  const posts: Posted[] = [];
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, route => {
    const body = route.request().postDataJSON() as Posted;
    posts.push(body);
    if (body.sentence_languages) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, edit_count: 4, status: 'succeeded' }) });
    return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ code: 'JOB_NOT_APPROVABLE', reason: 'EDIT_TEXT_WRONG_SCRIPT', message: 'EDIT_TEXT_WRONG_SCRIPT', details: { language, paths: [pathOf(body)] } }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  return posts;
}

const goalPath = (body: Posted) => `goals.${body.edited_result.goals.length - 1}.text`;

async function addGoalAndSave(page: Page, text = GOAL) {
  await page.locator('[data-edit-add="goals"]').click();
  const form = page.locator('[data-section-form="goals"]');
  await form.locator('textarea[name="text"]').fill(text);
  await form.locator('select[name="kind"]').selectOption('functional');
  await form.locator('input[name="measure"]').fill('10-metre walk test');
  await form.locator('button[type="submit"]').click();
  return form;
}

test('goals editor: the offer is inside the form; one click saves its current text declared, closes the form, once, at the current revision', async ({ page }) => {
  const posts = await open(page, 'ru', goalPath);
  const form = await addGoalAndSave(page);
  await expect.poll(() => posts.length).toBe(1);
  await expect(form.locator('[data-save-as-language-option]')).toHaveText(['Save as Uzbek (Latin)']);
  await expect(page.locator('[data-save-as-language]')).toHaveCount(1); // nowhere else: not in the top alert
  const hint = form.locator('[data-save-as-language-hint]');
  await expect(hint).toContainText('Uzbek (Latin)');
  await expect(hint).toContainText('rewrite it in Russian');
  await expect(page.locator('[data-save-as-language-option="en"]')).toHaveCount(0);
  await form.locator('[data-save-as-language-option="uz"]').dblclick(); // a double click posts once
  await expect.poll(() => posts.length).toBe(2);
  await page.waitForTimeout(500);
  expect(posts).toHaveLength(2);
  const path = goalPath(posts[0]);
  expect(posts[1].edited_result).toEqual(posts[0].edited_result);
  expect(posts[1].sentence_languages).toEqual({ [path]: 'uz' });
  expect(posts[0].sentence_languages).toBeUndefined();
  expect(posts[1].edited_language).toBe('ru');
  expect(posts[1].expected_master_revision).toBe(MASTER);
  expect(posts[0].expected_edit_count).toBe(3);
  expect(posts[1].expected_edit_count).toBe(3);
  // success closes the form like a normal save: no "Not saved", no open draft
  await expect(page.locator('[data-section-form="goals"]')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('Not saved');
});

test('retyping before the click: Save as posts the NEW text', async ({ page }) => {
  const posts = await open(page, 'ru', goalPath);
  const form = await addGoalAndSave(page);
  await expect.poll(() => posts.length).toBe(1);
  await form.locator('textarea[name="text"]').fill('Yuring, soʻng dam oling');
  await form.locator('[data-save-as-language-option="uz"]').click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1].edited_result.goals.at(-1)?.text).toBe('Yuring, soʻng dam oling');
  expect(posts[1].sentence_languages).toEqual({ [goalPath(posts[1])]: 'uz' });
});

test('cancelling removes the offer and nothing is posted afterwards', async ({ page }) => {
  const posts = await open(page, 'ru', goalPath);
  const form = await addGoalAndSave(page);
  await expect.poll(() => posts.length).toBe(1);
  await form.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.locator('[data-save-as-language]')).toHaveCount(0);
  await page.waitForTimeout(500);
  expect(posts).toHaveLength(1);
});

test('the view cannot be switched while the refused editor is open, so no offer can reach another view', async ({ page }) => {
  const posts = await open(page, 'ru', goalPath);
  const form = await addGoalAndSave(page);
  await expect.poll(() => posts.length).toBe(1);
  await expect(page.locator('[data-presentation-language="uz-cyrl"]').first()).toBeDisabled();
  await form.getByRole('button', { name: 'Cancel' }).click();
  await page.locator('[data-presentation-language="uz-cyrl"]').first().click();
  await expect(page).toHaveURL(/presentation_language=uz-cyrl/);
  await expect(page.locator('[data-save-as-language]')).toHaveCount(0);
  expect(posts).toHaveLength(1);
});

test('the Uzbek (Latin) view offers Russian and Uzbek (Cyrillic), the hint names both and the view', async ({ page }) => {
  const posts = await open(page, 'uz', goalPath);
  const form = await addGoalAndSave(page);
  await expect.poll(() => posts.length).toBe(1);
  const options = form.locator('[data-save-as-language-option]');
  await expect(options).toHaveText(['Save as Russian', 'Save as Uzbek (Cyrillic)']);
  await expect(form.locator('[data-save-as-language-hint]')).toContainText('Russian / Uzbek (Cyrillic)');
  await expect(form.locator('[data-save-as-language-hint]')).toContainText('rewrite it in Uzbek (Latin)');
  await expect(page.locator('[data-save-as-language-option="en"]')).toHaveCount(0);
  await options.nth(1).click();
  await expect.poll(() => posts.length).toBe(2);
  expect(Object.values(posts[1].sentence_languages ?? {})).toEqual(['uz-cyrl']);
  expect(posts[1].edited_language).toBe('uz');
});

test('the phase editor keeps its own error area: the offer is inside its form and its save is the one re-run', async ({ page }) => {
  const posts = await open(page, 'ru', () => 'phases.0.goal');
  await page.locator('[data-edit-toggle="phases"]').click();
  const form = page.locator('[data-phase-edit-form]');
  await form.locator('[name="0:goal"]').fill('Yuring, bosqichma-bosqich');
  await form.getByRole('button', { name: 'Save changes' }).click();
  await expect.poll(() => posts.length).toBe(1);
  await expect(page.locator('[data-save-as-language]')).toHaveCount(1);
  await form.locator('[name="0:goal"]').fill('Yuring, juda sekin');
  await form.locator('[data-save-as-language-option="uz"]').click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1].edited_result.phases[0].goal).toBe('Yuring, juda sekin');
  expect(posts[1].sentence_languages).toEqual({ 'phases.0.goal': 'uz' });
  await expect(page.locator('[data-phase-edit-form]')).toHaveCount(0); // success closes it like a normal save
});

test('two open editors: each offer carries only its own paths', async ({ page }) => {
  const posts = await open(page, 'ru', body => body.edited_result.phases[0].goal === 'Yuring, bosqichma-bosqich' ? 'phases.0.goal' : goalPath(body));
  const goals = await addGoalAndSave(page); // A: refused with its goal path
  await expect.poll(() => posts.length).toBe(1);
  await page.locator('[data-edit-toggle="phases"]').click();
  const phases = page.locator('[data-phase-edit-form]');
  await phases.locator('[name="0:goal"]').fill('Yuring, bosqichma-bosqich');
  await phases.getByRole('button', { name: 'Save changes' }).click(); // B: refused with its own path
  await expect.poll(() => posts.length).toBe(2);
  await expect(phases.locator('[data-save-as-language-option="uz"]')).toBeVisible();
  await goals.locator('[data-save-as-language-option="uz"]').click(); // A's offer: A's paths only
  await expect.poll(() => posts.length).toBe(3);
  expect(posts[2].sentence_languages).toEqual({ [goalPath(posts[0])]: 'uz' });
});

test('a declared resubmit that stops on a field check leaves no declaration on the next ordinary Save', async ({ page }) => {
  const posts = await open(page, 'ru', () => 'phases.0.goal');
  await page.locator('[data-edit-toggle="phases"]').click();
  const form = page.locator('[data-phase-edit-form]');
  await form.locator('[name="0:goal"]').fill('Yuring, bosqichma-bosqich');
  await form.getByRole('button', { name: 'Save changes' }).click();
  await expect.poll(() => posts.length).toBe(1);
  const days = form.locator('[name="0:days"]');
  const before = await days.inputValue();
  await days.fill('99999');
  await form.locator('[data-save-as-language-option="uz"]').click(); // stops on the length check, nothing is posted
  await page.waitForTimeout(400);
  expect(posts).toHaveLength(1);
  await days.fill(before);
  await form.locator('[name="0:goal"]').fill('Yuring, juda sekin');
  await form.getByRole('button', { name: 'Save changes' }).click(); // an ordinary Save: no stale declaration
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1].sentence_languages).toBeUndefined();
});

test('the phase add form: Save as posts once with the same registry selection plus the declaration, and closes', async ({ page }) => {
  const posts = await open(page, 'ru', body => `phases.0.exercises.${body.edited_result.phases[0].exercises.length - 1}.instructions`);
  await page.route('**/exercises/library?*', route => route.fulfill({ json: { total: 1, exercises: [{ exercise_id: 'RESP_DIAPHRAGM_001',
    display_name: { en: 'Canonical breathing exercise', ru: 'Дыхательное упражнение', 'uz-Latn': 'Nafas mashqi' }, approval_status: 'approved', has_video: false, video_status: 'unavailable' }] } }));
  await page.locator('[data-edit-add="phases"]').click();
  const form = page.locator('[data-phase-add-form]');
  await form.locator('[data-registry-picker]').getByRole('radio', { name: /Дыхательное/ }).check();
  await form.locator('textarea[name="instructions"]').fill('Sekin nafas oling, soʻng chiqaring');
  await form.getByRole('button', { name: 'Add exercise', exact: true }).click();
  await expect.poll(() => posts.length).toBe(1);
  await form.locator('[data-save-as-language-option="uz"]').dblclick();
  await expect.poll(() => posts.length).toBe(2);
  await page.waitForTimeout(500);
  expect(posts).toHaveLength(2);
  expect(posts[1].registry_selections).toEqual(posts[0].registry_selections);
  expect(Object.values(posts[1].registry_selections ?? {})).toEqual(['RESP_DIAPHRAGM_001']);
  expect(Object.values(posts[1].sentence_languages ?? {})).toEqual(['uz']);
  expect(posts[1].edited_result).toEqual(posts[0].edited_result);
  await expect(page.locator('[data-phase-add-form]')).toHaveCount(0);
});
