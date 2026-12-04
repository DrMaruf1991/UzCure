import { test, expect } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';
import fixture from './fixtures/audit-copd-generated-plan.json';

for (const [lang, label] of [
  ['en', 'clinical context item(s) require clinician input'],
  ['uz', 'klinik kontekst bandi boʻyicha shifokor maʼlumoti kerak'],
  ['uz-Cyrl', 'клиник контекст банди бўйича шифокор маълумоти керак'],
  ['ru', 'пункт(а) клинического контекста требуют данных от врача'],
]) {
  test(`single stated week and clinical-input reason are readable in ${lang}`, async ({ page }) => {
    await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), lang);
    const result = structuredClone(fixture);
    Object.assign(result.plan_metadata, { total_duration_weeks: null, total_duration_days: null });
    result.phases[0].duration = 'Week 11';
    result.phases[0].duration_days = 7;
    await mockRehabApi(page, { job: planJob({ result, output_language: 'en',
      escalation_reasons: [{ code: 'clinical_context_requires_clinician_input', count: 4 }] }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await expect(page.locator('[data-screen=plan]')).toBeVisible();
    /* One phase draws no timeline (a single bar says nothing); its recorded
       week is on the phase and the stated days are the plan's duration figure. */
    await expect(page.locator('#plan-phase-0 [data-phase-duration]')).toContainText('11');
    await expect(page.locator('[data-plan-tile="duration"]')).toContainText('7');
    await expect(page.locator('body')).toContainText(label);
    await expect(page.locator('body')).not.toContainText('clinical_context_requires_clinician_input');
  });
}
