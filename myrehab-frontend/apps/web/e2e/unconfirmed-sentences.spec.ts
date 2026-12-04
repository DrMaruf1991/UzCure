/* Staging 2026-10-30 (job d5255278): Uzbek Latin typed into the Russian view left a pending master whose every refresh
   stopped NORMALIZATION_UNVERIFIED, and the screen said "generate a new plan". The doctor's own sentences are now named,
   rewritten or removed in place (one Save, one edit) in the language they were saved in; in another language the screen only names
   the fields and switches the view. A wrong-script save is refused with the language to use. */
import { expect, test, type Page } from '@playwright/test';
import { PLAN_JOB, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

const MASTER = 'a'.repeat(64);
const TITLE = 'Dorilar ozaro tasir qilmaydi';
const DESCRIPTION = 'hech narsa anglaymaydi';
const TITLE_PATH = 'drug_interactions.0.title';
const DESCRIPTION_PATH = 'drug_interactions.0.description';

type Variant = 'edit' | 'other' | 'badpath' | 'unknown-language' | 'multi' | 'saved-uz';
const ROW1_TITLE = 'Boshqa dori ozaro tasiri';
const ROW1_DESCRIPTION = 'bu yerda tavsif';
function pendingJob(variant: Variant = 'edit') {
  const copied = structuredClone(planJob().result) as Record<string, unknown>;
  const rows = copied.drug_interactions as Array<Record<string, unknown>>;
  rows[0] = { ...rows[0], title: TITLE, description: DESCRIPTION };
  if (variant === 'multi') rows.push({ ...rows[0], title: ROW1_TITLE, description: ROW1_DESCRIPTION });
  copied.__meta = { ...(copied.__meta as Record<string, unknown>), presentation: {
    contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: MASTER, presentation_revision: 'b'.repeat(64),
    requested_language: 'ru', displayed_language: 'ru', requested_view_language: 'ru', requested_state: 'STALE', view_state: 'STALE',
    authority: 'doctor_edit', editable: variant === 'edit' || variant === 'badpath' || variant === 'multi' || variant === 'saved-uz', available_languages: ['ru'],
    locale_states: { en: 'STALE', ru: 'STALE', uz: 'STALE', 'uz-cyrl': 'STALE' },
    pending_localized_edit: { language: variant === 'unknown-language' ? 'xx' : 'ru', paths: [DESCRIPTION_PATH, TITLE_PATH],
      ...(variant === 'badpath' ? { sentences: [{ path: 'drug_interactions.5.title', text: TITLE }] } : variant === 'saved-uz' ? { sentences: [{ path: DESCRIPTION_PATH, text: DESCRIPTION, language: 'ru' }, { path: TITLE_PATH, text: TITLE, language: 'uz' }] } : variant === 'multi' ? { sentences: [{ path: DESCRIPTION_PATH, text: DESCRIPTION, language: 'ru' }, { path: TITLE_PATH, text: TITLE, language: 'ru' }, { path: 'drug_interactions.1.description', text: ROW1_DESCRIPTION, language: 'ru' }, { path: 'drug_interactions.1.title', text: ROW1_TITLE, language: 'ru' }] } : variant === 'edit' ? { sentences: [{ path: DESCRIPTION_PATH, text: DESCRIPTION, language: 'ru' }, { path: TITLE_PATH, text: TITLE, language: 'ru' }] } : {}) },
    fallback: null, refresh: { eligible: false, reason: 'PRESENTATIONS_CURRENT' },
  } };
  return planJob({ result: copied, review: syntheticPlanReview(copied, { revision: 0 }), output_language: 'ru' });
}

const operationOf = (extra: Record<string, unknown> = {}) => ({
  operation_id: 'op-1', job_id: PLAN_JOB, master_revision: MASTER, status: 'failed', calls_recorded: 1, max_calls: 4,
  deadline_at: '2030-01-01T00:00:00Z', cost_usd: null, cost_is_partial: false,
  error_code: 'PRESENTATION_REFRESH_NORMALIZATION_UNVERIFIED', retryable: false, name_words: [], unconfirmed_paths: [TITLE_PATH], ...extra });

type Posted = { sentence_languages?: Record<string, string>; edited_language: string; expected_master_revision: string; expected_edit_count: number; edited_result: Record<string, unknown> & { drug_interactions: Array<Record<string, unknown>> } };
async function open(page: Page, query: string, options: { variant?: Variant; operation?: Record<string, unknown>; edit?: { status: number; body: unknown } | Array<{ status: number; body: unknown }>; panel?: boolean } = {}) {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const job = pendingJob(options.variant ?? 'edit');
  await mockRehabApi(page, { job });
  await page.route(`**/plans/jobs/${PLAN_JOB}?*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job) }));
  await page.route(`**/plans/jobs/${PLAN_JOB}/presentations/refresh*`, route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(options.operation ?? operationOf()) }));
  const edits: Posted[] = [];
  await page.route(`**/plans/jobs/${PLAN_JOB}/edit`, route => {
    edits.push(route.request().postDataJSON());
    const answer = Array.isArray(options.edit) ? options.edit[Math.min(edits.length, options.edit.length) - 1] : options.edit;
    return route.fulfill({ status: answer?.status ?? 200, contentType: 'application/json',
      body: JSON.stringify(answer?.body ?? { job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' }) });
  });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}${query}`);
  if (options.panel !== false) await expect(page.locator('[data-plan-unconfirmed]')).toBeVisible();
  return { edits, served: job.result as Record<string, unknown> & { drug_interactions: Array<Record<string, unknown>> } };
}

/* The posted body is the served one with dose_applicability stripped (every edit does that) and exactly the intended changes. */
function postedShape(plan: Record<string, unknown>) {
  const copy = structuredClone(plan);
  for (const phase of (copy.phases as Array<{ exercises?: Array<Record<string, unknown>> }>) ?? []) for (const ex of phase.exercises ?? []) delete ex.dose_applicability;
  return copy;
}
const input = (page: Page, path: string) => page.locator(`[data-plan-unconfirmed-input="${path}"]`);
const save = (page: Page) => page.locator('[data-plan-unconfirmed-save]');

test('the pending view names both sentences; one Save posts every change in one edit', async ({ page }) => {
  const { edits, served } = await open(page, '');
  await expect(page.locator('[data-plan-not-ready]')).toHaveCount(0);
  await expect(page.locator(`[data-plan-unconfirmed-sentence="${TITLE_PATH}"]`)).toContainText(TITLE);
  await expect(page.locator(`[data-plan-unconfirmed-sentence="${DESCRIPTION_PATH}"]`)).toContainText(DESCRIPTION);
  await expect(page.locator(`[data-plan-unconfirmed-sentence="${TITLE_PATH}"] [data-plan-unconfirmed-badge]`)).toHaveText('Could not be confirmed');
  await expect(page.locator(`[data-plan-unconfirmed-sentence="${DESCRIPTION_PATH}"] [data-plan-unconfirmed-badge]`)).toHaveCount(0);
  await expect(input(page, TITLE_PATH)).toHaveAttribute('lang', 'ru');
  await expect(page.locator('[data-presentation-refresh]')).toContainText('Rewrite or remove them below');
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveCount(0);
  await expect(page.locator('[data-presentation-refresh] [data-plan-unconfirmed]')).toHaveCount(0); // outside the live region
  // the guide says why and both ways on, naming the real buttons (2026-11-02)
  await expect(page.locator('[data-plan-unconfirmed-why]')).toContainText('so they were saved as Russian');
  const how = page.locator('[data-plan-unconfirmed-how-step]');
  await expect(how).toHaveCount(3);
  await expect(how.nth(0)).toContainText('choose that language under “Written in”, press “Save changes”, then press “Prepare plan translations”');
  await expect(how.nth(1)).toContainText('rewrite each sentence in Russian, press “Save changes”, then press “Prepare plan translations”');
  await expect(how.nth(2)).toContainText('mark the row “Remove”');
  await expect(how.nth(2)).not.toContainText('add the item again');
  await expect(page.locator('[data-plan-unconfirmed]')).not.toContainText('{');
  await expect(save(page)).toBeDisabled(); // nothing changed
  await input(page, TITLE_PATH).fill('   ');
  await expect(save(page)).toBeDisabled(); // a kept text may not be blank
  await input(page, TITLE_PATH).fill('Лекарства не взаимодействуют');
  await input(page, DESCRIPTION_PATH).fill('Ничего особенного нет');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  const expected = postedShape(served) as typeof served;
  expected.drug_interactions[0] = { ...expected.drug_interactions[0], title: 'Лекарства не взаимодействуют', description: 'Ничего особенного нет' };
  expect(edits[0].edited_result).toEqual(expected);
  expect(edits[0].edited_language).toBe('ru');
  expect(edits[0].expected_master_revision).toBe(MASTER);
  expect(edits[0].expected_edit_count).toBe(0);
  expect(edits[0].sentence_languages).toBeUndefined(); // nothing was relabelled
});

test('Remove marks a row; Save asks once, then posts the plan without the row', async ({ page }) => {
  const { edits, served } = await open(page, '');
  let dialogs = 0;
  page.on('dialog', dialog => { dialogs += 1; expect(dialog.message()).toContain('Drug interactions'); void dialog.accept(); });
  await page.locator(`[data-plan-unconfirmed-remove="${DESCRIPTION_PATH}"]`).click();
  await expect(input(page, DESCRIPTION_PATH)).toBeDisabled();
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  expect(dialogs).toBe(1);
  const expected = postedShape(served) as typeof served;
  expected.drug_interactions = [];
  expect(edits[0].edited_result).toEqual(expected);
  expect(edits[0].edited_language).toBe('ru');
  expect(edits[0].sentence_languages).toBeUndefined();
});

test('another language: the notice names the fields and switches the view; nothing is edited or posted there', async ({ page }) => {
  const { edits } = await open(page, '&presentation_language=uz', { variant: 'other', panel: false });
  await expect(page.locator('[data-plan-not-ready]')).toBeVisible();
  const box = page.locator('[data-presentation-refresh-switch]');
  await expect(box).toContainText('could not be confirmed (2)');
  await expect(box).toContainText('Drug interactions');
  // why, and two steps naming both languages and the real buttons (2026-11-02)
  await expect(box.locator('[data-presentation-refresh-switch-why]')).toContainText('so they were saved as Russian');
  const steps = box.locator('[data-presentation-refresh-switch-step]');
  await expect(steps).toHaveCount(2);
  await expect(steps.nth(0)).toContainText('Open the Russian view');
  await expect(steps.nth(1)).toContainText('choose the language you wrote each sentence in under “Written in”');
  await expect(steps.nth(1)).toContainText('mark their row “Remove”');
  await expect(steps.nth(1)).toContainText('“Save changes” and “Prepare plan translations”');
  await expect(box).not.toContainText('{');
  await expect(page.locator('[data-plan-unconfirmed]')).toHaveCount(0);
  await expect(page.locator('[data-presentation-refresh-generate]')).toHaveCount(0);
  await expect(page.locator('[data-presentation-refresh]')).not.toContainText('cannot be translated again');
  await box.getByRole('button', { name: 'Open the Russian view to fix them' }).click();
  await expect(page).toHaveURL(/presentation_language=ru/);
  expect(edits).toEqual([]);
});

for (const [name, operation] of [['expired', operationOf({ status: 'expired', error_code: null })], ['another failure code', operationOf({ error_code: 'PRESENTATION_REFRESH_FAILED' })]] as const) {
  test(`${name} keeps its own copy: no panel, no switch, the Generate link stays`, async ({ page }) => {
    await open(page, '&presentation_language=uz', { variant: 'other', operation, panel: false });
    await expect(page.locator('[data-presentation-refresh]')).toContainText('cannot be translated again');
    await expect(page.locator('[data-presentation-refresh-generate]')).toBeVisible();
    await expect(page.locator('[data-presentation-refresh-switch]')).toHaveCount(0);
  });
  test(`${name} in the edit view shows no panel`, async ({ page }) => {
    await open(page, '', { operation, panel: false });
    await expect(page.locator('[data-plan-presentation]')).toBeVisible();
    await expect(page.locator('[data-plan-unconfirmed]')).toHaveCount(0);
  });
}

test('an edit refused as the wrong language shows the language to write in and the fields in the edit view', async ({ page }) => {
  const { edits } = await open(page, '', { edit: { status: 409, body: { code: 'JOB_NOT_APPROVABLE', reason: 'EDIT_TEXT_WRONG_SCRIPT', message: 'EDIT_TEXT_WRONG_SCRIPT', details: { language: 'ru', paths: [DESCRIPTION_PATH, TITLE_PATH] } } } });
  await input(page, TITLE_PATH).fill('Dorilar ozaro tasir qiladi');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  const text = page.locator('body');
  await expect(text).toContainText('is not in Russian');
  await expect(text).toContainText('Choose the language you wrote it in under “Written in”, or write it in Russian');
  await expect(text).not.toContainText('Switch the view'); // the other views are withheld for a pending master
  await expect(text).toContainText('Fields to review');
});

test('the panel sits outside the status row, full width', async ({ page }) => {
  await open(page, '');
  await expect(page.locator('[role="status"] [data-plan-unconfirmed]')).toHaveCount(0);
  await expect(page.locator('[data-plan-presentation] [data-plan-unconfirmed]')).toHaveCount(0);
});

test('removing one sentence removes its whole row: the other sentence is not editable and not checked', async ({ page }) => {
  const { edits, served } = await open(page, '');
  page.on('dialog', dialog => void dialog.accept());
  await input(page, TITLE_PATH).fill('');
  await expect(save(page)).toBeDisabled(); // a kept text may not be blank
  await page.locator(`[data-plan-unconfirmed-remove="${DESCRIPTION_PATH}"]`).click();
  await expect(input(page, TITLE_PATH)).toBeDisabled();
  await expect(save(page)).toBeEnabled();
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  const expected = postedShape(served) as typeof served;
  expected.drug_interactions = [];
  expect(edits[0].edited_result).toEqual(expected);
});

test('a path that does not resolve posts nothing and says to reload', async ({ page }) => {
  const { edits } = await open(page, '', { variant: 'badpath' });
  await input(page, 'drug_interactions.5.title').fill('Лекарства не взаимодействуют');
  await save(page).click();
  await expect(page.locator('body')).toContainText('no longer matches the saved plan');
  expect(edits).toEqual([]);
});

test('an unrecognised edit language gives no switch notice', async ({ page }) => {
  await open(page, '&presentation_language=uz', { variant: 'unknown-language', panel: false });
  await expect(page.locator('[data-plan-not-ready]')).toBeVisible();
  await expect(page.locator('[data-presentation-refresh-switch]')).toHaveCount(0);
});

test('Written in: choosing uz for a sentence posts the unchanged body and sentence_languages; the select never offers English', async ({ page }) => {
  const { edits, served } = await open(page, '');
  const select = page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`);
  await expect(select).toHaveValue('ru'); // preselected with the saved language
  await expect(select.getByRole('option', { name: /\S/ })).toHaveText(['Russian', 'Uzbek (Latin)', 'Uzbek (Cyrillic)']);
  await expect(page.getByRole('option', { name: 'English' })).toHaveCount(0);
  await expect(save(page)).toBeDisabled();
  await select.selectOption('uz');
  await expect(input(page, TITLE_PATH)).toHaveAttribute('lang', 'uz');
  await expect(input(page, DESCRIPTION_PATH)).toHaveAttribute('lang', 'ru');
  await expect(save(page)).toBeEnabled(); // the choice itself is a change
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  expect(edits[0].edited_result).toEqual(postedShape(served));
  expect(edits[0].sentence_languages).toEqual({ [TITLE_PATH]: 'uz' });
  expect(edits[0].edited_language).toBe('ru');
  expect(edits[0].expected_master_revision).toBe(MASTER);
});

test('relabel, rewrite and removal in one Save: the language keys follow the removed row', async ({ page }) => {
  const { edits, served } = await open(page, '', { variant: 'multi' });
  page.on('dialog', dialog => void dialog.accept());
  await page.locator(`[data-plan-unconfirmed-remove="${DESCRIPTION_PATH}"]`).click();
  // a removed row has no language choice
  await expect(page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`)).toHaveCount(0);
  await expect(page.locator(`[data-plan-unconfirmed-language="${DESCRIPTION_PATH}"]`)).toHaveCount(0);
  await page.locator('[data-plan-unconfirmed-language="drug_interactions.1.title"]').selectOption('uz');
  await input(page, 'drug_interactions.1.description').fill('Описание на русском');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  const expected = postedShape(served) as typeof served;
  expected.drug_interactions = [{ ...expected.drug_interactions[1], description: 'Описание на русском' }];
  expect(edits[0].edited_result).toEqual(expected);
  expect(edits[0].sentence_languages).toEqual({ 'drug_interactions.0.title': 'uz' }); // was drug_interactions.1.title
});

test('SENTENCE_LANGUAGE_NOT_PENDING is said plainly with the fields', async ({ page }) => {
  const { edits } = await open(page, '', { edit: { status: 409, body: { code: 'JOB_NOT_APPROVABLE', reason: 'SENTENCE_LANGUAGE_NOT_PENDING', message: 'SENTENCE_LANGUAGE_NOT_PENDING', details: { paths: [TITLE_PATH] } } } });
  await page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`).selectOption('uz');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  await expect(page.locator('body')).toContainText('The sentence is no longer waiting for confirmation. Reload the plan and try again.');
  await expect(page.locator('body')).toContainText('Fields to review');
});

test('a wrong-script refusal names the declared language even when the view is another one', async ({ page }) => {
  const { edits } = await open(page, '', { edit: { status: 409, body: { code: 'JOB_NOT_APPROVABLE', reason: 'EDIT_TEXT_WRONG_SCRIPT', message: 'EDIT_TEXT_WRONG_SCRIPT', details: { language: 'uz', paths: [TITLE_PATH] } } } });
  await page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`).selectOption('uz');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  const text = page.locator('body');
  await expect(text).toContainText('is not in Uzbek (Latin)');
  await expect(text).toContainText('Choose the language you wrote it in under “Written in”, or write it in Uzbek (Latin)');
  await expect(text).not.toContainText('the language of the view you are reading');
});

test('a sentence saved as Uzbek: preselected, a rewrite names Uzbek again, switching back names Russian', async ({ page }) => {
  const { edits } = await open(page, '', { variant: 'saved-uz' });
  const select = page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`);
  await expect(select).toHaveValue('uz');
  await expect(select).toHaveAttribute('aria-describedby', /unconfirmed-field-/);
  await expect(input(page, TITLE_PATH)).toHaveAttribute('lang', 'uz');
  await expect(save(page)).toBeDisabled();
  await input(page, TITLE_PATH).fill('Dorilar bir-biriga taʼsir qilmaydi');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  expect(edits[0].sentence_languages).toEqual({ [TITLE_PATH]: 'uz' }); // the rewrite is still Uzbek: said again
  expect(edits[0].edited_result.drug_interactions[0].title).toBe('Dorilar bir-biriga taʼsir qilmaydi');
});

test('a sentence saved as Uzbek and switched back to Russian posts an explicit ru', async ({ page }) => {
  const { edits, served } = await open(page, '', { variant: 'saved-uz' });
  await page.locator(`[data-plan-unconfirmed-language="${TITLE_PATH}"]`).selectOption('ru');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  expect(edits[0].sentence_languages).toEqual({ [TITLE_PATH]: 'ru' });
  expect(edits[0].edited_result).toEqual(postedShape(served));
});

test('the panel refusal has no Save as buttons: its statement points to Written in', async ({ page }) => {
  const refused = { status: 409, body: { code: 'JOB_NOT_APPROVABLE', reason: 'EDIT_TEXT_WRONG_SCRIPT', message: 'EDIT_TEXT_WRONG_SCRIPT', details: { language: 'ru', paths: [TITLE_PATH] } } };
  const { edits } = await open(page, '', { edit: refused });
  await input(page, TITLE_PATH).fill('Dorilar ozaro tasir qiladi');
  await save(page).click();
  await expect.poll(() => edits.length).toBe(1);
  await expect(page.locator('body')).toContainText('Choose the language you wrote it in under “Written in”');
  await expect(page.locator('[data-save-as-language]')).toHaveCount(0);
});
