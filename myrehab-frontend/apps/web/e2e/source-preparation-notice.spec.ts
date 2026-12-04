import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

/* Words withheld from the model calls for privacy keep a plan from appearing
   fully assessed (backend approval_use_case.source_preparation_awaiting_doctor).
   Until 3 Oct 2026 this notice was informational, with no control, while the
   plan read as fully assessed. */
const notices = {
  en: 'For privacy, words after a patient label that might identify the patient were withheld from AI processing, and the plan was prepared without them.',
  ru: 'Для защиты конфиденциальности слова после метки пациента, которые могли бы его идентифицировать, не передавались ИИ, и план подготовлен без них.',
  uz: 'Maxfiylikni himoyalash uchun bemor belgisidan keyingi, uni tanitishi mumkin boʻlgan soʻzlar sun’iy intellektga yuborilmadi va reja ularsiz tayyorlandi.',
  'uz-Cyrl': 'Махфийликни ҳимоялаш учун бемор белгисидан кейинги, уни танитиши мумкин бўлган сўзлар сунъий интеллектга юборилмади ва режа уларсиз тайёрланди.',
};

function withNotice(language: string, detail: string, reviewed = false) {
  const result = structuredClone(PLAN_RESULT);
  Object.assign(result.__meta.safety, { source_preparation_notices: [{ code: 'SOURCE_PREPARATION_REDACTION', detail, detail_language: language,
    redactions: [{ reason: 'ambiguous_patient_descriptor', source_id: 'case_history', clinical_content_may_have_been_withheld: true }] }] });
  if (reviewed) Object.assign(result.__meta, { source_preparation_review: { state: 'REVIEWED', revision: 1, doctor_id: 7 } });
  return result;
}

for (const [language, detail] of Object.entries(notices)) {
  test(`withheld words await the doctor's review before approval in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => { localStorage.setItem('myrehab_lang', lang); localStorage.setItem('uzcure.lang', lang); }, language);
    const edits: unknown[] = [];
    page.on('request', request => {
      if (new URL(request.url()).pathname.endsWith(`/plans/jobs/${PLAN_JOB}/edit`) && request.method() === 'POST') edits.push(request.postDataJSON());
    });
    await mockRehabApi(page, { job: planJob({ result: withNotice(language, detail), output_language: language }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const notice = page.locator('[data-source-preparation-notice]');
    await expect(notice).toBeVisible();
    await expect(notice).toHaveAttribute('data-source-preparation-review', 'pending');
    await expect(notice).toContainText(detail);
    await expect(notice.locator('[lang]')).toHaveAttribute('lang', language);
    await expect(notice).not.toContainText('ambiguous_patient_descriptor');
    // Approval's checklist names it, and a manual tick cannot clear it.
    await expect(page.locator('[data-attention="source-preparation"]').first()).toBeAttached();
    const submit = notice.locator('[data-source-preparation-review-submit]');
    await expect(submit).toHaveCount(1);
    await submit.click();
    await expect.poll(() => edits.length).toBe(1);
    const body = edits[0] as { edited_result?: { plan_metadata?: Record<string, unknown> } };
    expect(body.edited_result?.plan_metadata?.source_preparation_reviewed).toBe(true);
  });

  test(`a reviewed notice stays visible without a control in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => { localStorage.setItem('myrehab_lang', lang); localStorage.setItem('uzcure.lang', lang); }, language);
    await mockRehabApi(page, { job: planJob({ result: withNotice(language, detail, true), output_language: language }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const notice = page.locator('[data-source-preparation-notice]');
    await expect(notice).toHaveAttribute('data-source-preparation-review', 'reviewed');
    await expect(notice).toContainText(detail);
    await expect(notice.locator('button, [role="button"]')).toHaveCount(0);
    await expect(page.locator('[data-attention="source-preparation"]')).toHaveCount(0);
  });
}

test('older plans without source preparation metadata remain openable', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-identity]')).toBeVisible();
  await expect(page.locator('[data-source-preparation-notice]')).toHaveCount(0);
});
