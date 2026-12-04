import { expect, test } from '@playwright/test';
import { mockRehabApi, RUN_JOB } from './fixtures/rehab-generation';

test('typed held assessment uses its output language and explicitly labels unverified original source', async ({ page }) => {
  const { heldJob } = await import('./fixtures/rehab-generation');
  await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'en'));
  await mockRehabApi(page, { job: { ...heldJob(), output_language: 'uz', result: {
    artifact_type: 'clinical_context_assessment', pipeline: 'three-layer', output_language: 'uz', presentation_format: 'typed_assessment/1', presentation_verification: 'not_independently_verified',
    required_clinician_inputs: ['Saqlangan asl klinik matn'], clinical_data_conflicts: [], uncertainty: [],
    source_provenance: { kind: 'original_gate_findings', findings: [{ detail: 'Original source note' }] },
  } } });
  await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
  const detail = page.locator('[data-progression-detail]');
  await expect(detail).toHaveAttribute('lang', 'uz');
  await expect(detail).toContainText('Saqlangan asl klinik matn');
  await expect(detail.locator('[data-presentation-verification]')).toHaveAttribute('data-presentation-verification', 'not_independently_verified');
  await expect(detail.locator('[data-progression-source]')).toHaveCount(1);
  await detail.locator('[data-progression-source] [data-disclosure-toggle]').click();
  await expect(detail).toContainText('Original source note');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
});
