import { expect, test } from '@playwright/test';
import { RUN_JOB, failedJob, mockRehabApi } from './fixtures/rehab-generation';

for (const [language, explanation] of [
  ['en', 'No verified plan is available. This attempt cannot be resumed. Contact your clinic administrator before starting again.'],
  ['ru', 'Проверенный план недоступен. Продолжить эту попытку нельзя. Перед новой попыткой обратитесь к администратору клиники.'],
  ['uz', 'Tekshirilgan reja mavjud emas. Bu urinishni davom ettirib boʻlmaydi. Qayta boshlashdan oldin klinika maʼmuriga murojaat qiling.'],
  ['uz-Cyrl', 'Текширилган режа мавжуд эмас. Бу уринишни давом эттириб бўлмайди. Қайта бошлашдан олдин клиника маъмурига мурожаат қилинг.'],
]) {
  test(`budget refusal explains the administrator remedy in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
    await mockRehabApi(page, { job: { ...failedJob(), error_code: 'GENERATION_SPEND_CAP_REACHED', failure_class: 'validation', retryable: false } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome).toContainText(explanation);
    await expect(outcome).not.toContainText('GENERATION_SPEND_CAP_REACHED');
    await expect(outcome.locator('[data-outcome-action="retry"]')).toHaveCount(0);
  });
}

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`identical localized outcome and reason appear once in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
    await mockRehabApi(page, { job: { ...failedJob(),
      error_code: 'CANDIDATE_TECHNICAL_FAILURE:claim_unverified', retryable: false,
    } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome.locator('[data-outcome-body]')).toBeVisible();
    await expect(outcome.locator('[data-outcome-reason]')).toHaveCount(0);
  });
}

for (const [language, explanation] of [
  ['en', 'The generation service connection was interrupted. No verified plan is available.'],
  ['ru', 'Соединение с сервисом генерации прервано. Проверенный план недоступен.'],
  ['uz', 'Reja yaratish xizmati bilan aloqa uzildi. Tekshirilgan reja mavjud emas.'],
  ['uz-Cyrl', 'Режа яратиш хизмати билан алоқа узилди. Текширилган режа мавжуд эмас.'],
]) {
  test(`interrupted provider connection is described without a timeout claim in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
    await mockRehabApi(page, { job: { ...failedJob(), error_code: 'PROVIDER_UNAVAILABLE', failure_class: 'transient', retryable: false } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    await expect(page.locator('[data-progression-outcome="technical_failure"]')).toContainText(explanation);
  });
}

// Existing copy does not infer whether an assessment occurred from a technical error.
for (const [language, explanation] of [
  ['en', "No further clinical findings are available here."],
  ['ru', "Дополнительные клинические выводы здесь недоступны."],
  ['uz', "Bu yerda qoʻshimcha klinik xulosalar mavjud emas."],
  ['uz-Cyrl', "Бу ерда қўшимча клиник хулосалар мавжуд эмас."],
]) {
  test(`technical failure does not imply a completed clinical assessment in ${language}`, async ({ page }) => {
    await page.addInitScript((lang) => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job: {
      ...failedJob(), progress_step: 'assess_patient_context',
      error_code: 'TOOL_CALL_MISSING', failure_class: 'technical',
      error_message: 'The provider response did not satisfy the declared tool schema.',
    } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome).toBeVisible();
    await expect(outcome.getByText(explanation, { exact: true })).toBeVisible();
    await expect(outcome).not.toContainText('The full assessment behind the hold');
  });
}

for (const [language, explanation] of [
  ['en', "A cited source or exercise could not be confirmed. No verified plan is available."],
  ['ru', "Не удалось подтвердить указанный источник или упражнение. Проверенный план недоступен."],
  ['uz', "Koʻrsatilgan manba yoki mashq tasdiqlanmadi. Tekshirilgan reja mavjud emas."],
  ['uz-Cyrl', "Кўрсатилган манба ёки машқ тасдиқланмади. Текширилган режа мавжуд эмас."],
]) {
  test(`the recorded technical source-reference reason is visible in ${language}`, async ({ page }) => {
    await page.addInitScript((lang) => localStorage.setItem('myrehab_lang', lang), language);
    await mockRehabApi(page, { job: {
      ...failedJob(), progress_step: 'assess_patient_context',
      error_code: 'CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced',
    } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const outcome = page.locator('[data-progression-outcome="technical_failure"]');
    await expect(outcome.getByText(explanation, { exact: true })).toBeVisible();
  });
}
