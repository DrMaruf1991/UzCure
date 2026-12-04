import { test, expect } from '@playwright/test';
import { mockRehabApi, failedJob, heldJob, PATIENT_ID, RUN_JOB } from './fixtures/rehab-generation';
import { selectedValue } from './support/kit-select';

const history = '  Earlier English case.\nDo not load the left leg until cleared.  ';
const original = {job_id: RUN_JOB, patient_id: PATIENT_ID, case_history_text: history, patient_gender: 'male', output_language: 'en', attachments_require_review: true};
const path = `/dashboard/composer?patient_id=${PATIENT_ID}&source_job_id=${RUN_JOB}`;
test.beforeEach(async ({page}) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, {job: {...failedJob(), job_id: RUN_JOB, patient_id: PATIENT_ID, outcome_kind:'technical', retryable:false, output_language:'en'}});
});

for (const language of ['en', 'ru', 'uz', 'uz-cyrl']) {
  test(`fresh-tab failed-case return restores exact input and resolved ${language}`, async ({page}) => {
    const writes: string[] = [];
    page.on('request', r => {if(r.url().includes('/api/plans/') && r.method() !== 'GET') writes.push(r.method()+' '+r.url());});
    await page.route('**/case-input?*', route => route.fulfill({json:{...original, output_language:language}}));
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    await page.getByRole('button', {name:'Back to the case',exact:true}).click();
    await expect(page).toHaveURL(new RegExp(`source_job_id=${RUN_JOB}`));
    await expect(page.locator('#composer-history')).toHaveValue(history);
    // Sex and language are kit Selects now, not native <select>s.
    await expect.poll(() => selectedValue(page.locator('#composer-language'))).toBe(language);
    await expect.poll(() => selectedValue(page.locator('#composer-sex'))).toBe('male');
    await expect(page.getByTestId('submitted-case-recovery')).toContainText('They have not been restored');
    expect(writes).toEqual([]);
  });
}

test('a new draft typed while the earlier case loads wins, with an explicit undoable choice', async ({page}) => {
  let release!: () => void;
  const pending = new Promise<void>(resolve => {release=resolve;});
  await page.route('**/case-input?*', async route => {await pending;await route.fulfill({json:original});});
  await page.goto(path);
  await page.locator('#composer-history').fill('My new unsent draft must not be replaced.');
  release();
  await expect(page.getByTestId('submitted-case-recovery')).toContainText('Your current draft is unchanged');
  await expect(page.locator('#composer-history')).toHaveValue('My new unsent draft must not be replaced.');
  await page.getByText('Review the earlier case',{exact:true}).click();
  await page.getByRole('button',{name:'Use this earlier case',exact:true}).click();
  await expect(page.locator('#composer-history')).toHaveValue(history);
  await page.reload();
  await page.getByRole('button',{name:'Restore my previous draft',exact:true}).click();
  await expect(page.locator('#composer-history')).toHaveValue('My new unsent draft must not be replaced.');
});

test('a stored local draft survives source recovery', async ({page}) => {
  await page.addInitScript(() => sessionStorage.setItem('uzcure.intakeDraft',JSON.stringify({patientId:42,scope:'1:qa',history:'Previously saved unsent draft.',gender:'female',language:'ru'})));
  await page.route('**/case-input?*', route => route.fulfill({json:original}));
  await page.goto(path);
  await expect(page.getByTestId('submitted-case-recovery')).toContainText('Your current draft is unchanged');
  await expect(page.locator('#composer-history')).toHaveValue('Previously saved unsent draft.');
  await expect.poll(() => selectedValue(page.locator('#composer-language'))).toBe('ru');
});

test('mismatched case response is rejected', async ({page}) => {
  await page.route('**/case-input?*', route => route.fulfill({json:{...original,patient_id:43}}));
  await page.goto(path);
  await expect(page.getByTestId('submitted-case-recovery')).toContainText('could not be loaded');
  await expect(page.locator('#composer-history')).toHaveValue('');
});

test('switching patients discards an outstanding recovery response', async ({page}) => {
  let release!: () => void;
  const pending = new Promise<void>(resolve => {release=resolve;});
  await page.route('**/case-input?*', async route => {await pending;await route.fulfill({json:original}).catch(()=>{});});
  await page.goto(path);
  await expect(page.locator('#composer-history')).toBeVisible();
  await page.locator('#composer-patient').fill('Malika Saidova');
  await expect(page).toHaveURL(/patient_id=43/);
  release();
  await expect(page.locator('#composer-history')).toHaveValue('');
  await expect(page.getByTestId('submitted-case-recovery')).toHaveCount(0);
});

for (const language of ['en', 'ru', 'uz', 'uz-cyrl']) {
  test(`held findings accompany input without becoming facts: ${language}`, async ({page}) => {
    const questions = {en:'Confirm the current restriction.',ru:'Уточните действующее ограничение.',uz:'Amaldagi cheklovni aniqlang.','uz-cyrl':'Амалдаги чекловни аниқланг.'};
    const question = questions[language as keyof typeof questions];
    const held = {...heldJob(),job_id:RUN_JOB,patient_id:PATIENT_ID,output_language:language};
    held.result.required_clinician_inputs = [question];
    await page.route(`**/plans/jobs/${RUN_JOB}`, route=>route.fulfill({json:held}));
    await page.route('**/case-input?*', route=>route.fulfill({json:{...original,output_language:language}}));
    const writes:string[]=[];
    page.on('request',r=>{if(r.url().includes('/plans/') && r.method()!=='GET')writes.push(r.url());});
    await page.goto(path);
    await expect(page.getByTestId('submitted-case-recovery')).toContainText(question);
    await expect(page.locator('#composer-history')).toHaveValue(history);
    await page.locator('#composer-history').fill(history+' Doctor correction.');
    await expect(page.locator('#composer-history')).toHaveValue(history+' Doctor correction.');
    expect(writes).toEqual([]);
  });
}

test('findings for another patient cannot enter the case editor', async ({page})=>{
  await page.route(`**/plans/jobs/${RUN_JOB}`,route=>route.fulfill({json:{...heldJob(),job_id:RUN_JOB,patient_id:43}}));
  await page.route('**/case-input?*',route=>route.fulfill({json:original}));
  await page.goto(path);
  await expect(page.getByTestId('submitted-case-recovery')).toContainText('could not be loaded');
  await expect(page.locator('#composer-history')).toHaveValue('');
  await expect(page.getByTestId('submitted-case-recovery')).not.toContainText('Acute signal reported');
});
