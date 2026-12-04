import {test,expect} from '@playwright/test';
import {mockRehabApi,PATIENT_ID} from './fixtures/rehab-generation';
import {present} from './support/present';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

/* The Remove control is reached by its hook and named from the locale of the
   page under test: an English name looked up on a Russian page waited 30 s
   for a button that exists under another name. */
const REMOVE: Record<string, string> = { en: en.planRemoveFile, ru: ru.planRemoveFile, uz: uz.planRemoveFile, 'uz-Cyrl': uzCyrl.planRemoveFile };

// Actual four-file upload at1180x720 shrank the editor to29px.
for(const viewport of[{width:1180,height:720},{width:1440,height:900}]){
 test(`four documents preserve editor and expose their controls ${viewport.width}`,async({page})=>{
  await page.setViewportSize(viewport);
  await mockRehabApi(page);
  let id=0;
  await page.route('**/api/plans/upload-document',route=>route.fulfill({json:{document_id:++id,extracted_text:'Synthetic staging attachment audit '+id,extraction_method:'text'}}));
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.locator('#composer-history')).toBeVisible();
  await page.locator('#composer-history').fill('Synthetic restored draft for attachment layout verification.');
  await page.waitForTimeout(500); // Persist the patient-bound draft before reload.
  await page.reload();
  await expect(page.locator('#composer-history')).toHaveValue('Synthetic restored draft for attachment layout verification.');
  for(let i=0;i<4;i++) await page.locator('input[type=file]').nth(i).setInputFiles({name:`audit-${i}.txt`,mimeType:'text/plain',buffer:Buffer.from('Synthetic staging attachment audit')});
  /* The files are listed openly, with their count and state on the status
     line above them (the rebuilt intake, 8c863cd1: the Align UI FileUpload
     list; no disclosure to open). */
  const details=page.locator('[data-composer-uploads]');
  await expect(details.locator('[data-composer-uploads-status]')).toContainText('Documents (4)');
  await expect(details.locator('[data-composer-uploads-status]')).toContainText('Ready');
  await expect(details.locator('[data-upload-item]')).toHaveCount(4);
  await expect(details.locator('[data-upload-item]').first()).toBeVisible();
  await present(details.locator('[data-upload-item]'), 4);
  // The editor keeps its floor (6rem from xl, 12 rows below) whatever is
  // attached; the documents section is its own section under the case, so
  // the list is never painted under the editor (the rebuilt intake, 2026-09-28).
  const floor=viewport.width>=1280?96:192;
  expect(await page.locator('#composer-history').evaluate(e=>e.getBoundingClientRect().height)).toBeGreaterThanOrEqual(floor);
  const overlap=await page.evaluate(()=>{const t=document.querySelector('#composer-history')!.getBoundingClientRect(),a=document.querySelector('[data-composer-attachments]')!.getBoundingClientRect();return t.bottom>a.top+1;});
  expect(overlap,'the editor never paints over the attachment list').toBe(false);
  const lastRemove=details.locator('[data-upload-remove]').last();
  await expect(lastRemove).toHaveAccessibleName(REMOVE.en);
  await lastRemove.click();
  await expect(details.locator('[data-upload-item]')).toHaveCount(3);
  // FE-2: documents are sent as their own sources; none was appended to the case.
  expect(await page.locator('#composer-history').inputValue()).toBe('Synthetic restored draft for attachment layout verification.');
 });
}

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
 test(`upload failure keeps the case and presents usable file guidance in ${language}`, async ({ page }) => {
  await page.addInitScript(l => localStorage.setItem('myrehab_lang', l), language);
  await mockRehabApi(page);
  await page.route('**/api/plans/upload-document', route => route.fulfill({status:400,json:{success:false,error:{code:'BAD_REQUEST',message:'File type not supported. Allowed: pdf, doc, docx, txt, jpg, jpeg, png'}}}));
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await page.locator('#composer-history').fill('Synthetic file-error audit history.');
  await page.locator('input[type=file]').nth(3).setInputFiles({name:'unsupported.exe',mimeType:'application/octet-stream',buffer:Buffer.from('Not executable: synthetic upload fixture.')});
  const details=page.locator('[data-composer-uploads]');
  await expect(details.locator('[role="alert"]')).toContainText('PDF, DOC, DOCX, TXT, JPG, JPEG');
  await expect(details).not.toContainText('File type not supported. Allowed:');
  await expect(page.locator('#composer-history')).toHaveValue('Synthetic file-error audit history.');
  const removeFailed = details.locator('[data-upload-remove]');
  await expect(removeFailed).toHaveCount(1);
  await expect(removeFailed).toHaveAccessibleName(REMOVE[language]);
  await removeFailed.click();
  await expect(details).toHaveCount(0);
 });
}
