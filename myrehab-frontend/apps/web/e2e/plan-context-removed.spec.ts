/* WHAT THE PLAN DID NOT COVER IS DRAWN; THE PIPELINE'S OWN RECORDS ARE NOT.
 *
 * 2026-09-25 the clinic removed the "Clinical context needing review" block,
 * and with it the author's uncertainty and omitted sections. 2026-09-30 the
 * owner's rule is zero silent field loss: live, 6 of 6 fresh staging plans
 * carried 3-5 deferred sections whose reasons were the only explanation for an
 * empty medication, monitoring or diet section. So each deferred section with
 * its reason, and what remains uncertain, are drawn in the plan overview, in
 * every interface language.
 *
 * The terms the author kept in their original form are drawn there too
 * (f93d2dba), under their own heading, and the screen measures them like any
 * rendered field (plan-rendered-fields.json). The server's language check
 * accepts exactly these words on the author's declaration and checks only
 * their shape, so whether one is a published name or a phrase left
 * untranslated is the doctor's to see (fail closed). Each term is tagged as
 * its own language (lang=""), never as the plan's or the interface's.
 *
 * What stays off the screen is not clinical content for the doctor: the
 * pipeline's internal disclosure records under __meta.safety. The old block
 * and its heading do not come back.
 */
import { expect, test } from '@playwright/test';

import { PLAN_JOB, PLAN_RESULT, mockRehabApi, planJob } from './fixtures/rehab-generation';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

const RECORDED = {
  uncertainty: 'Unclear whether the chest pain was exertional.',
  omitted: 'Recorded reason the diet was left out.',
  untranslated: 'Nordic walking poles',
  gap: 'Pain control after discharge has not yet been reviewed separately.',
  obligation: 'Do not carry drinks while using the walking frame.',
  absence: 'Recorded clinical disclosure about an absent value.',
};
// The heading as it was written in each language before the removal.
const OLD_HEADINGS = ['Clinical context needing review', 'Клинический контекст для проверки', 'Koʻrib chiqilishi kerak boʻlgan klinik maʼlumotlar', 'Кўриб чиқилиши керак бўлган клиник маълумотлар'];

for (const [lang, dict] of [['en', en], ['ru', ru], ['uz', uz], ['uz-Cyrl', uzCyrl]] as const) {
  test(`deferred sections and uncertainty are drawn; pipeline records are not (${lang})`, async ({ page }) => {
    const result = structuredClone(PLAN_RESULT) as typeof PLAN_RESULT & Record<string, unknown>;
    Object.assign(result, {
      uncertainty: [RECORDED.uncertainty],
      omitted_sections: [{ section: 'diet_plan', reason: RECORDED.omitted }],
      untranslated_terms: [RECORDED.untranslated],
    });
    Object.assign(result.__meta.safety, {
      disclosed_absences: [RECORDED.absence],
      clinical_gap_disclosures: [{ disclosure_id: 'uncertainty.0', category: 'uncertainty', text: RECORDED.gap }],
      uncovered_case_obligations: [{ fact_id: 'monitoring_boundaries.2', category: 'monitoring_boundaries', fact_text: RECORDED.obligation }],
      availability_notices: [{ kind: 'content_withheld', path: 'medication_schedule.1' }],
      disclosure_provenance: [{ disclosure_id: 'missing:1', source_text: 'Исходное наблюдение', text: RECORDED.absence }],
    });
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
    await mockRehabApi(page, { job: planJob({ result }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    // The old block and its heading do not come back.
    await expect(page.locator('#plan-clinical-context, #plan-omitted, #plan-uncertainty, #plan-untranslated, #plan-recorded-disclosures')).toHaveCount(0);
    const text = await page.locator('main').textContent();
    for (const line of OLD_HEADINGS) expect(text, line).not.toContain(line);
    // Drawn: each deferred section with its reason, and the uncertainty.
    const notCovered = page.locator('[data-plan-not-covered]');
    await expect(notCovered.locator('[data-omitted-section]')).toHaveCount(1);
    await expect(notCovered).toContainText(RECORDED.omitted);
    await notCovered.locator('[data-plan-uncertainty] [data-disclosure-toggle]').click();
    await expect(notCovered).toContainText(RECORDED.uncertainty);
    // Drawn: the terms kept in their original form, under their heading in the
    // interface language, each in its own language, and measured by the
    // screen's statement of its own condition.
    const terms = notCovered.locator('[data-plan-original-terms]');
    await expect(terms.getByRole('heading', { name: dict.planOriginalTermsLabel, exact: true })).toBeVisible();
    await expect(terms.locator('[lang=""]')).toHaveText([RECORDED.untranslated]);
    await expect
      .poll(async () => JSON.parse((await page.getByTestId('plan-workspace').getAttribute('data-plan-condition')) ?? '{}').fields?.untranslated_terms)
      .toEqual([1, 1]);
    // Not drawn: the pipeline's internal records.
    for (const line of [RECORDED.gap, RECORDED.obligation, RECORDED.absence]) expect(text, line).not.toContain(line);
    // Kept: the plan, its sections, the attention list and the decision.
    await expect(page.locator('#plan-attention')).toBeVisible();
    await expect(page.locator('[data-plan-main] #plan-decision')).toHaveCount(1);
    await expect(page.locator('#phases')).toContainText(PLAN_RESULT.phases[0].exercises[0].name);
    await expect(page.locator('[data-plan-decision-bar]')).toBeVisible();
  });
}
