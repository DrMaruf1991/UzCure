import { test, expect } from '@playwright/test';
import { mockRehabApi, PATIENT_ID } from './fixtures/rehab-generation';
for (const [language, immediate, retained] of [['en', 'immediately', 'Removing a file'], ['ru', 'сразу', 'Удаление файла'], ['uz', 'darhol', 'Faylni olib tashlash'], ['uz-Cyrl', 'дарҳол', 'Файлни олиб ташлаш']]) {
  test(`document disclosure matches upload and removal behavior in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page);
    let uploads = 0;
    await page.route('**/api/plans/upload-document', route => {
      uploads += 1;
      return route.fulfill({ json: { document_id: 321, extracted_text: 'Document restriction retained for clinician review.', extraction_method: 'text' } });
    });
    await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
    await page.locator('#composer-history').fill('Original clinician history.');
    await page.locator('input[type=file]').first().setInputFiles({ name: 'audit.txt', mimeType: 'text/plain', buffer: Buffer.from('Synthetic document') });
    await expect.poll(() => uploads).toBe(1); // No Generate action has occurred.
    /* FE-2: the document is sent once, as its own source. Its text is read in
       its row and is never appended to the case history. */
    await expect(page.locator('[data-upload-text]')).toContainText('Document restriction retained');
    await expect(page.locator('#composer-history')).toHaveValue('Original clinician history.');
    /* The attached files, their state and the disclosure of what upload and
       removal do are in view without a disclosure to open (the rebuilt intake,
       8c863cd1: the Align UI FileUpload list). */
    const list = page.locator('[data-composer-uploads]');
    await expect(list).toBeVisible();
    const note = list.locator('[data-composer-uploads-note]');
    await expect(note).toHaveCount(1);
    await expect(note).toContainText(immediate);
    await expect(note).toContainText(retained);
    await list.locator('[data-upload-item] [data-upload-remove]').click();
    await expect(list).toHaveCount(0);
    await expect(page.locator('#composer-history')).toHaveValue('Original clinician history.');
  });
}
