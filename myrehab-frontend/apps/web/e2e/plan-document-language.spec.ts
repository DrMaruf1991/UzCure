import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

/* ONE INTERFACE LANGUAGE (PlanDocumentLocale). Every label follows the reader's
   interface language; only the plan's own clinical text keeps the plan's
   language, tagged as such. The earlier rule — labels in the plan's language —
   put 167–181 labels per screen in a language the doctor had not chosen. */
const CORPUS = { en, ru, uz, 'uz-Cyrl': cyrl } as const;
for (const [output, ui, normalized] of [
  ['en', 'ru', 'en'], ['ru', 'en', 'ru'], ['uz', 'en', 'uz'], ['uz-cyrl', 'ru', 'uz-Cyrl'], ['ru', 'uz', 'ru'], ['en', 'uz-Cyrl', 'en'],
] as const) {
  test(`a recorded ${output} plan keeps its clinical text while every label follows the ${ui} interface`, async ({ page }) => {
    const corpus = CORPUS[ui];
    await page.addInitScript(value => { localStorage.setItem('uzcure.lang', value); localStorage.setItem('myrehab_lang', value); }, ui);
    const clinical = 'Stored clinical string — unchanged / Ўзгармаган / неизменённый';
    const result = { ...PLAN_RESULT, safety_alerts: [{ alert: clinical, detail: '' }], claim_provenance: [{ claim_text: clinical, claim_path: 'safety_alerts.0', grounding_source: 'external_evidence', applicability: 'unknown', conflict_status: 'unknown', freshness_status: 'unknown', evidence_pmids: ['38158722'] }] };
    await mockRehabApi(page, { job: planJob({ output_language: output, result, escalated: true, escalation_reasons: ['caution_verdict'] }) });
    const writes: string[] = [];
    page.on('request', request => { if (request.method() === 'POST') writes.push(request.url()); });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const doc = page.getByTestId('plan-workspace');
    await expect(doc).toHaveAttribute('lang', ui);
    await expect(doc).toHaveAttribute('data-plan-language', normalized);
    await expect(page.locator('html')).toHaveAttribute('lang', ui);
    await expect(doc.locator('#claims [data-section-toggle]')).toContainText(corpus.planEvidenceTitle);
    await expect(doc).toContainText(corpus.escCautionVerdict);
    /* The clinical text is the plan's own, unchanged, and tagged with the plan's language. */
    await expect(doc.locator(`[lang="${normalized}"]`).filter({ hasText: clinical }).first()).toBeVisible();
    const downloadPromise = page.waitForEvent('download');
    await doc.getByRole('button', { name: corpus.planSaveCopy, exact: true }).click();
    const download = await downloadPromise;
    const saved = JSON.parse(await readFile((await download.path())!, 'utf8'));
    expect(saved.schema_version).toBe('uzcure-plan-copy/1.0.0');
    expect(saved.clinical_language).toBe(normalized);
    expect(saved.approval_status).toBe('not_approved');
    expect(saved.plan.safety_alerts).toEqual(result.safety_alerts);
    expect(saved.plan.claim_provenance).toEqual(result.claim_provenance);
    await page.emulateMedia({ media: 'print' });
    await expect(doc).toHaveAttribute('lang', ui);
    await expect(doc.locator('#claims [data-section-toggle]')).toContainText(corpus.planEvidenceTitle);
    expect(writes).toEqual([]);
  });
}

test('an unrecorded plan language says so, and labels stay in the interface language', async ({ page }) => {
  await page.addInitScript(() => { localStorage.setItem('uzcure.lang', 'ru'); localStorage.setItem('myrehab_lang', 'ru'); });
  await mockRehabApi(page, { job: planJob({ output_language: null }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-plan-language-state="unavailable"]')).toContainText(ru.planDocumentLanguageMissing);
  await expect(page.getByTestId('plan-workspace')).toHaveAttribute('lang', 'ru');
  await expect(page.getByTestId('plan-workspace')).not.toHaveAttribute('data-plan-language');
  /* Medicines are the case's record, not a prescription (2026-09-26). */
  await expect(page.locator('#meds [data-section-toggle]')).toContainText(ru.planMedRecordTitle);
});
