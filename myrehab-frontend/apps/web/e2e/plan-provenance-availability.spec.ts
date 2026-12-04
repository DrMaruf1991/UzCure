import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

const labels = {
  en: ['Internal exercise registry', 'No PubMed identifiers recorded', 'Catalog source', 'Evidence grade', 'Not stated'],
  ru: ['Внутренний реестр упражнений', 'Идентификаторы PubMed не указаны', 'Источник каталога', 'Уровень доказательности', 'Не указано'],
  uz: ['Ichki mashqlar reyestri', 'PubMed identifikatorlari qayd etilmagan', 'Katalog manbasi', 'Dalillar darajasi', 'Koʻrsatilmagan'],
  'uz-Cyrl': ['Ички машқлар реестри', 'PubMed идентификаторлари қайд этилмаган', 'Каталог манбаси', 'Далиллар даражаси', 'Кўрсатилмаган'],
};

// Recorded case5 has registry rows with a catalog source/grade but no PMIDs,
// one proposed row with a PMID but no catalog source/grade, and patient-grounded
// claim rows without PMIDs. Preserve those distinct states; empty is never N/A.
function result(rewardDay = '') {
  const exercise = PLAN_RESULT.phases[0].exercises[0];
  return {
    ...PLAN_RESULT,
    plan_metadata: { ...PLAN_RESULT.plan_metadata, reward_day: rewardDay },
    phases: [{ ...PLAN_RESULT.phases[0], exercises: [
      { ...exercise, origin: 'registry', evidence_source: 'BACPR Standards 2023', evidence_level: 'B', evidence_pmids: [] },
      { ...exercise, origin: 'ai_suggested', evidence_source: '', evidence_level: '', evidence_pmids: ['39932103'] },
    ] }],
    claim_provenance: [
      { claim_path: 'plan_metadata.diagnosis_short', claim_text: PLAN_RESULT.plan_metadata.diagnosis_short, grounding_source: 'patient_context', applicability: 'uncertain', conflict_status: 'unchecked', freshness_status: 'unknown', evidence_pmids: [] },
      { claim_path: 'phases.0.goal', claim_text: PLAN_RESULT.phases[0].goal, grounding_source: 'external_evidence', applicability: 'uncertain', conflict_status: 'unchecked', freshness_status: 'unknown', evidence_pmids: ['39932103'] },
    ],
  };
}

for (const [locale, copy] of Object.entries(labels)) {
  test(`recorded source and absence fields remain explicit in ${locale}`, async ({ page }) => {
    /* Labels follow the reader's interface language (PlanDocumentLocale), so
       each locale's labels are read under that locale's interface. */
    await page.addInitScript((l) => { localStorage.setItem('uzcure.lang', l); localStorage.setItem('myrehab_lang', l); }, locale);
    await mockRehabApi(page, { job: planJob({ output_language: locale, result: result() }) });
    const writes: string[] = [];
    page.on('request', request => { if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) writes.push(request.url()); });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await expect(page.locator('[data-exercise-evidence]')).toHaveCount(2);
    for (const disclosure of await page.locator('[data-exercise-evidence]').all()) if (await disclosure.getAttribute('open') === null) await disclosure.locator('[data-disclosure-toggle]').click();
    const claimsToggle = page.locator('#claims [data-section-toggle]');
    if (await claimsToggle.getAttribute('aria-expanded') === 'false') await claimsToggle.click();
    const recorded = (path: string) => page.locator(`[data-recorded-field="${path}"]`);
    await expect(recorded('phases.0.exercises.0.origin')).toHaveText(copy[0]);
    await expect(recorded('phases.0.exercises.0.evidence_pmids')).toHaveText(copy[1]);
    await expect(recorded('claim_provenance.0.evidence_pmids')).toHaveText(copy[1]);
    await expect(recorded('phases.0.exercises.1.evidence_source')).toContainText(copy[2]);
    await expect(recorded('phases.0.exercises.1.evidence_level')).toContainText(copy[3]);
    await expect(recorded('phases.0.exercises.1.evidence_level')).toContainText(copy[4]);
    await expect(recorded('plan_metadata.reward_day')).toHaveAttribute('data-recorded-state', 'unavailable');
    await expect(recorded('plan_metadata.reward_day')).toContainText(copy[4]);
    await expect(page.locator('[data-exercise-path="phases.0.exercises.1"] a[href="https://pubmed.ncbi.nlm.nih.gov/39932103/"]')).toBeVisible();
    await expect(page.locator('#claims [data-claim-row]').nth(1).getByRole('link', { name: '39932103' })).toBeVisible();
    await expect(page.locator('[data-exercise-path="phases.0.exercises.0"]')).toContainText('BACPR Standards 2023');
    expect(writes).toEqual([]);
  });
}

test('a recorded optional day retains its supplied value without an unavailable state', async ({ page }) => {
  await mockRehabApi(page, { job: planJob({ result: result('Case-specific recorded day') }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const day = page.locator('[data-recorded-field="plan_metadata.reward_day"]');
  await expect(day).toHaveAttribute('data-recorded-state', 'recorded');
  await expect(day).toContainText('Case-specific recorded day');
});
