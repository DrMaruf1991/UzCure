import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

for (const locale of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`recorded evidence filters and print preserve all 95 statements in ${locale}`, async ({ page }) => {
    const claim_provenance = Array.from({ length: 95 }, (_, index) => ({
      claim_path: `medication_schedule.${index}.instructions`, claim_text: `Synthetic recorded statement ${index}`,
      grounding_source: index % 2 ? 'patient_context' : 'external_evidence',
      applicability: 'applicable', conflict_status: index % 3 ? 'clear' : 'unchecked', freshness_status: 'unknown',
      evidence_pmids: index === 0 ? ['12345678', 'fdalabel:synthetic-set:7:warnings'] : [],
    }));
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), locale);
    await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, claim_provenance } }) });
    await page.route('**/plans/jobs**', route => route.request().method() === 'GET'
      ? route.fallback() : route.fulfill({ status: 405, body: '{}' }));
    await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-plan-nav="plan-evidence-section"]').click();
    const evidence = page.locator('[data-plan-evidence]');
    const visible = evidence.locator('[data-claim-row]:visible');
    await expect(visible).toHaveCount(95);
    await evidence.locator('[data-evidence-filter="source"]').selectOption('external_evidence');
    await evidence.locator('[data-evidence-filter="status"]').selectOption('unchecked');
    await expect(visible).toHaveCount(16);
    await expect(evidence.locator('[data-evidence-count]')).toContainText('16');
    await expect(evidence.locator('[data-evidence-count]')).toContainText('95');
    await evidence.locator('[data-evidence-search]').fill('FDALABEL:synthetic-set:7');
    await expect(visible).toHaveCount(1);
    await expect(visible.locator('[data-evidence-source-id]')).toContainText('fdalabel:synthetic-set:7:warnings');
    await expect(visible.getByRole('link', { name: '12345678', exact: true })).toHaveAttribute('href', 'https://pubmed.ncbi.nlm.nih.gov/12345678/');
    await expect(evidence.locator('[data-claim-row]')).toHaveCount(95);
    await page.emulateMedia({ media: 'print' });
    await expect(visible).toHaveCount(95);
    await page.emulateMedia({ media: 'screen' });
    await evidence.locator('[data-evidence-search]').fill('No matching synthetic record');
    await expect(visible).toHaveCount(0);
    await expect(evidence.locator('[data-evidence-empty]')).toBeVisible();
    await evidence.locator('[data-evidence-clear]').click();
    await expect(visible).toHaveCount(95);
  });
}
