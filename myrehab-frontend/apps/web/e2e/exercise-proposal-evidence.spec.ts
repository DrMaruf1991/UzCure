import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

// Fixture regression, not live proof: candidate cases2/3 recorded
// NOT_APPLICABLE findings. The retained-proposal contract maps those findings
// to delivered paths. A PMID's presence does not overturn that verdict.
const copy = {
  en: ['Proposed — not verified', 'grounded in retrieved literature'],
  ru: ['Предложено — не проверено', 'обосновано найденной литературой'],
  uz: ['Taklif — tekshirilmagan', 'topilgan adabiyotga asoslangan'],
  'uz-Cyrl': ['Таклиф — текширилмаган', 'топилган адабиётга асосланган'],
};

const constraintCopy = {
  en: ['The prescribed loading is not supported.', 'Doctor: confirm the patient-specific loading.'],
  ru: ['Назначенная нагрузка не подтверждена.', 'Врач: уточните индивидуальную нагрузку.'],
  // Exact strings from the offline backend domain-constraints fixture, not live output.
  uz: ['Joriy yelka harakati cheklovlari', 'Ushbu mashqning takrorlar soni va xavfsiz harakat chegarasi', 'Yelka uchun ruxsat etilgan harakat chegarasi va mashq miqdorini belgilang.'],
  'uz-Cyrl': ['Белгиланган юклама тасдиқланмаган.', 'Шифокор: бемор учун юкламани аниқлаштиринг.'],
};

function proposalResult(record: Record<string, unknown>) {
  const exercise = PLAN_RESULT.phases[0].exercises[0];
  return {
    ...PLAN_RESULT,
    phases: [{ ...PLAN_RESULT.phases[0], exercises: [
      { ...exercise, origin: 'ai_suggested', evidence_pmids: ['39932103'] },
      { ...exercise, name: 'Independently supported comparison', origin: 'ai_suggested', evidence_pmids: ['39932103'] },
    ] }],
    __meta: { ...PLAN_RESULT.__meta, artifact: { doctor_review_proposals: record } },
  };
}

for (const [lang, labels] of Object.entries(copy)) {
  test(`a cited but refused exercise is labelled unverified in ${lang}`, async ({ page }) => {
    await page.addInitScript(l => { localStorage.setItem('uzcure.lang', l); localStorage.setItem('myrehab_lang', l); }, lang);
    const result = proposalResult({
      'phases.0.exercises.0': { verified: false, verdict: 'NOT_APPLICABLE', original_path: 'phases.0.exercises.2', reason_codes: ['VERIFY_NOT_APPLICABLE'] },
      'phases.0.exercises.1': { verified: true, verdict: 'SUPPORTED', original_path: 'phases.0.exercises.3' },
    });
    await mockRehabApi(page, { job: planJob({ result, output_language: lang }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const row = page.locator('[data-exercise-path="phases.0.exercises.0"]');
    await row.locator('[data-exercise-evidence] [data-disclosure-toggle]').click();
    await expect(row).toContainText(labels[0]);
    await expect(row).not.toContainText(labels[1]);
    await expect(row.getByRole('link', { name: '39932103' })).toBeVisible();
    const supported = page.locator('[data-exercise-path="phases.0.exercises.1"]');
    await supported.locator('[data-exercise-evidence] [data-disclosure-toggle]').click();
    await expect(supported).not.toContainText(labels[0]);
    await expect(supported).toContainText(labels[1]);
  });
}

test('a refused descendant belongs only to its delivered exercise, not its original index', async ({ page }) => {
  await mockRehabApi(page, { job: planJob({ result: proposalResult({
    'phases.0.exercises.1.instructions': { verified: false, verdict: 'UNSUPPORTED', original_path: 'phases.0.exercises.0.instructions' },
  }) }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  for (const disclosure of await page.locator('[data-exercise-evidence] [data-disclosure-toggle]').all()) await disclosure.click();
  await expect(page.locator('[data-exercise-path="phases.0.exercises.0"]')).not.toContainText('Proposed — not verified');
  await expect(page.locator('[data-exercise-path="phases.0.exercises.1"]')).toContainText('Proposed — not verified');
  await expect(page.locator('[data-exercise-path="phases.0.exercises.1"]')).not.toContainText('grounded in retrieved literature');
});

for (const [lang, context] of Object.entries(constraintCopy)) {
  test(`author constraints remain visible on only the delivered exercise in ${lang}`, async ({ page }) => {
    await page.addInitScript(l => { localStorage.setItem('uzcure.lang', l); localStorage.setItem('myrehab_lang', l); }, lang);
    const constraint = { claim_path: 'phases.0.exercises.0.instructions', support_state: 'UNSUPPORTED', missing_support: context.slice(0, -1), clarification_request: context.at(-1) };
    const result = proposalResult({
      'phases.0.exercises.1.instructions': { verified: false, verdict: 'SUPPORTED', original_path: 'phases.0.exercises.0.instructions', reason_codes: ['AUTHOR_CONSTRAINTS_UNRESOLVED'], authored_constraints: [constraint] },
      // Multiple findings for one delivered exercise must not repeat the same clinical context.
      'phases.0.exercises.1.dosage': { verified: false, verdict: 'SUPPORTED', authored_constraints: [constraint] },
    });
    await mockRehabApi(page, { job: planJob({ result, output_language: lang }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const row = page.locator('[data-exercise-path="phases.0.exercises.1"]');
    await row.locator('[data-exercise-evidence] [data-disclosure-toggle]').click();
    for (const line of context) await expect(row.getByText(line, { exact: true })).toHaveCount(1);
    for (const line of context) await expect(row.getByText(line, { exact: true })).toBeVisible();
    const neighbour = page.locator('[data-exercise-path="phases.0.exercises.0"]');
    for (const line of context) await expect(neighbour).not.toContainText(line);
    await expect(row).toContainText(copy[lang as keyof typeof copy][0]);
    await expect(row).not.toContainText(copy[lang as keyof typeof copy][1]);
  });
}
