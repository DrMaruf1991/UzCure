import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

const headings = {
  en: ['Not covered by this plan', 'Stated uncertainty', 'Terms kept in their original form'],
  ru: ['Не охвачено этим планом', 'Заявленная неопределённость', 'Термины в исходной форме'],
  uz: ['Ushbu reja qamrab olmagan', 'Bildirilgan noaniqlik', 'Asl shaklida saqlangan atamalar'],
  'uz-Cyrl': ['Ушбу режа қамраб олмаган', 'Билдирилган ноаниқлик', 'Асл шаклида сақланган атамалар'],
};
for (const [language, labels] of Object.entries(headings)) {
  test(`clinical omissions, uncertainty and original terms remain accessible in ${language}`, async ({ page }) => {
    const result = structuredClone(PLAN_RESULT);
    Object.assign(result, {
      omitted_sections: [{ section: 'Recorded monitoring omission', reason: 'Individual measurement limits were not supplied.' }],
      uncertainty: ['The date of the current assessment is not documented.'],
      untranslated_terms: ['Timed Up and Go', 'Berg Balance Scale'],
    });
    await page.addInitScript(lang => { localStorage.setItem('myrehab_lang', lang); localStorage.setItem('uzcure.lang', lang); }, language);
    await mockRehabApi(page, { job: planJob({ result, output_language: language }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-plan-nav-strip]:visible [data-plan-nav="overview"]').click();
    const coverage = page.locator('[data-plan-not-covered]');
    await expect(coverage).toContainText(labels[0]);
    await expect(coverage.locator('[data-omitted-section]')).toContainText('Individual measurement limits were not supplied.');
    await coverage.locator('[data-plan-uncertainty] [data-disclosure-toggle]').click();
    await expect(coverage).toContainText(labels[1]);
    await expect(coverage.getByText('The date of the current assessment is not documented.', { exact: true })).toBeVisible();
    const terms = coverage.locator('[data-plan-original-terms]');
    await expect(terms).toBeVisible();
    await expect(terms).toContainText(labels[2]);
    await expect(terms).toContainText('Timed Up and Go');
    await expect(terms).toContainText('Berg Balance Scale');
    /* Control audit: no element whose role is button or checkbox, by control type and role attribute. */
    await expect(terms.locator('button, input[type="button"], input[type="submit"], input[type="reset"], input[type="image"], input[type="file"], [role="button"]')).toHaveCount(0);
    await expect(terms.locator('input[type="checkbox"], [role="checkbox"]')).toHaveCount(0);
  });
}
