import { expect, test } from '@playwright/test';
import { jobRecord, serveJobRecord } from './fixtures/job-records';

const messages = {
  en: ['These proposals lack verified evidence. Review each one before sending the plan to the patient.', 'Retraction checks covered supplied publication metadata and the local registry only. Current worldwide status is unconfirmed; doctor review is required.', 'Only required evidence questions were searched. Supplementary searches were not performed.'],
  ru: ['Эти предложения не подтверждены проверенными доказательствами. Рассмотрите каждое перед отправкой плана пациенту.', 'Проверка отзыва публикаций охватывала только предоставленные метаданные и локальный реестр. Актуальный статус во всём мире не подтверждён; требуется проверка врача.', 'Поиск выполнен только по необходимым вопросам доказательной базы. Дополнительные поиски не проводились.'],
  uz: ['Bu takliflar tekshirilgan dalillar bilan tasdiqlanmagan. Rejani bemorga yuborishdan oldin har birini koʻrib chiqing.', 'Maqolalarning qaytarib olinishi faqat taqdim etilgan metamaʼlumotlar va mahalliy reyestr boʻyicha tekshirildi. Dunyo boʻyicha joriy holat tasdiqlanmagan; shifokor tekshiruvi zarur.', 'Faqat zarur dalil savollari boʻyicha qidiruv bajarildi. Qoʻshimcha qidiruvlar oʻtkazilmadi.'],
  'uz-Cyrl': ['Бу таклифлар текширилган далиллар билан тасдиқланмаган. Режани беморга юборишдан олдин ҳар бирини кўриб чиқинг.', 'Мақолаларнинг қайтариб олиниши фақат тақдим этилган метамаълумотлар ва маҳаллий реестр бўйича текширилди. Дунё бўйича жорий ҳолат тасдиқланмаган; шифокор текшируви зарур.', 'Фақат зарур далил саволлари бўйича қидирув бажарилди. Қўшимча қидирувлар ўтказилмади.'],
};
const codes = ['CLINICAL_PROPOSAL_AWAITING_DOCTOR', 'EVIDENCE_RETRACTION_STATUS_LIMITED', 'SUPPLEMENTARY_SEARCHES_NOT_REQUESTED'];
const details = ['These proposals lack verified evidence and require explicit Doctor review before Patient delivery.', 'Source retraction checks are limited to supplied publication metadata and the local registry. Current worldwide retraction status is not independently certified; Doctor review is required.', "Policy limits retrieval to the assessment's required knowledge gaps."];
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`October policy review findings retain their meaning in ${language}`, async ({ page }) => {
    test.setTimeout(120_000);
    const job = jobRecord('succeeded');
    job.result = {...job.result!, findings: codes.map((code, i) => ({finding_id: `october-${i}`, code, message_key: `finding.${code}`, detail: details[i]}))};
    await serveJobRecord(page, job, undefined, language);
    await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
    await page.getByTestId('plan-workspace').waitFor({state: 'visible', timeout: 90_000});
    for (let i = 0; i < codes.length; i++) {
      const finding = page.locator(`[data-finding="october-${i}"]`);
      await expect(finding).toContainText(messages[language][i]);
      await expect(finding).not.toContainText(details[i]);
      await expect(finding).toHaveAttribute('data-disposition', 'pending');
    }
  });
}

test('unknown finding types remain independent decisions and extra clinical prose survives', async ({ page }) => {
  test.setTimeout(120_000);
  const job = jobRecord('succeeded');
  const clinical = details[0] + ' The patient reports new pain during transfers.';
  job.result = {...job.result!, findings: [
    {finding_id:'unknown-a', code:'FUTURE_REVIEW_A', detail:'First independent review concern.'},
    {finding_id:'unknown-b', code:'FUTURE_REVIEW_B', detail:'Second independent review concern.'},
    {finding_id:'clinical-extra', code:codes[0], detail:clinical},
  ]};
  await serveJobRecord(page, job);
  await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
  await page.getByTestId('plan-workspace').waitFor({state: 'visible', timeout: 90_000});
  const first = page.locator('[data-finding="unknown-a"]');
  const second = page.locator('[data-finding="unknown-b"]');
  await expect(first).toBeVisible();
  await expect(second).toBeVisible();
  await first.getByLabel('Acknowledge', {exact:true}).check();
  await expect(first).toHaveAttribute('data-disposition','acknowledged');
  await expect(second).toHaveAttribute('data-disposition','pending');
  await expect(page.locator('[data-finding="clinical-extra"]')).toContainText(clinical);
});

const remainingMessages = {
  "en": [
    "Clinical safety concerns require doctor review before patient delivery.",
    "Confirm the stated missing information before approving the plan. Its wording was not independently verified in the plan language."
  ],
  "ru": [
    "Клинические вопросы безопасности требуют проверки врача перед передачей плана пациенту.",
    "Подтвердите указанные недостающие сведения перед утверждением плана. Их формулировка на языке плана не прошла независимую проверку."
  ],
  "uz": [
    "Klinik xavfsizlik masalalari rejani bemorga yuborishdan oldin shifokor tekshiruvini talab qiladi.",
    "Rejani tasdiqlashdan oldin koʻrsatilgan yetishmayotgan maʼlumotlarni tasdiqlang. Ularning reja tilidagi ifodasi mustaqil tekshirilmagan."
  ],
  "uz-Cyrl": [
    "Клиник хавфсизлик масалалари режани беморга юборишдан олдин шифокор текширувини талаб қилади.",
    "Режани тасдиқлашдан олдин кўрсатилган етишмаётган маълумотларни тасдиқланг. Уларнинг режа тилидаги ифодаси мустақил текширилмаган."
  ]
};
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`clinical safety and disclosure findings are explained in ${language}`, async ({page}) => {
    const job = jobRecord('succeeded');
    const codes = ['CLINICAL_SAFETY_REVIEW', 'DISCLOSURE_AWAITING_DOCTOR'];
    job.result = {...job.result!, findings: codes.map((code, i) => ({finding_id: `remaining-${i}`, code, message_key: `finding.${code}`, detail: `Original diagnostic ${i}`}))};
    await serveJobRecord(page, job, undefined, language);
    await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
    await page.getByTestId('plan-workspace').waitFor({state: 'visible', timeout: 90_000});
    for (let i = 0; i < codes.length; i++) {
      const finding = page.locator(`[data-finding="remaining-${i}"]`);
      await expect(finding).toContainText(remainingMessages[language][i]);
      await expect(finding).toContainText(`Original diagnostic ${i}`);
      await expect(finding).toHaveAttribute('data-disposition', 'pending');
    }
  });
}
