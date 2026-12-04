/* WHAT INDEPENDENT VERIFICATION REFUSED REACHES THE DOCTOR (2026-09-25).
 * A held run whose verifier rejected items carries one typed reason per item
 * (backend candidate_runner._typed_assessment_hold): what is wrong, as a key
 * this screen words in the doctor's language, and the item's own text in the
 * plan's language. The typed path used to drop them, so the doctor was held
 * without being told which items to fix. */
import { expect, test } from '@playwright/test';

import { RUN_JOB, heldJob, mockRehabApi } from './fixtures/rehab-generation';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

const ITEMS = ['Упражнение для верхней конечности 1', 'Упражнение для верхней конечности 2', 'Упражнение для верхней конечности 3'];

function typedHold() {
  const job = heldJob();
  return {
    ...job,
    output_language: 'ru',
    result: {
      ...job.result,
      presentation_format: 'typed_assessment/1',
      output_language: 'ru',
      required_clinician_inputs: [],
      hold: {
        kind: 'clinical',
        reasons: ITEMS.map((detail, index) => ({
          code: 'verification_issue',
          message_key: 'prog.held.verificationDose',
          detail,
          claim_path: `phases.${index}.exercises.0`,
        })),
      },
    },
  };
}

for (const [lang, dict] of [['en', en], ['ru', ru], ['uz', uz], ['uz-Cyrl', uzCyrl]] as const) {
  test(`each item verification refused is named with what to fix (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
    await mockRehabApi(page, { job: typedHold() });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const reasons = page.locator('[data-screen="progress"] [data-hold-reason="verification_issue"]');
    await expect(reasons).toHaveCount(3);
    for (let i = 0; i < 3; i += 1) {
      await expect(reasons.nth(i)).toContainText(dict['prog.held.verificationDose']);
      await expect(reasons.nth(i)).toContainText(ITEMS[i]);
    }
    // Never the "no reason" fallback when the record names the items.
    await expect(page.locator('[data-screen="progress"]')).not.toContainText(dict['prog.held.reasonUnstated']);
  });
}
