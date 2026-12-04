import { expect, test } from "@playwright/test";
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from "./fixtures/rehab-generation";
import en from "../src/locales/en.json";
import ru from "../src/locales/ru.json";
import uz from "../src/locales/uz.json";
import uzCyrl from "../src/locales/uz-Cyrl.json";

/* A CASE THAT NAMES A MEDICINE IS NEVER SUMMARISED AS "NO MEDICATIONS".
 *
 * Found live on staging (job c24f3f5d, uz-cyrl, 2026-09-30): the case said the
 * patient takes metformin, the engine filed that under the fact code
 * `medication` and built no schedule (no dose was given), and the plan screen
 * told the doctor "Дорилар қайд этилмаган" - no medications recorded. Two
 * roots: the summary line described the patient from an empty plan section,
 * and the "prescription details needed" warning read a field the engine
 * stopped writing (backend 5e0c371a). Here the warning names the case's
 * medicine and the summary line speaks only of the plan, in four languages.
 *
 * Since backend 59eb4abf the engine sends an extracted fact as a source
 * excerpt whose `medication` code is the case assessment's unverified reading
 * (fact_authority.py doctor_source_facts). Web d1481820 then listed only
 * accepted records, so the medicine vanished from the warning: silently
 * dropped. It is stated, as the assessment's reading, in the doctor's words;
 * an accepted record's medicine is stated as the record's. */
const LOCALES = { en, ru, uz, "uz-Cyrl": uzCyrl } as const;
const QUOTE = "takes metformin 500 mg";
const DENIALS = ["No medications recorded.", "No medications or interactions recorded.", "Препараты не записаны.", "Дорилар қайд этилмаган.", "Dorilar qayd etilmagan."];

/** An extracted excerpt, exactly as the engine writes it (doctor_source_facts). */
const excerpt = (category: string, source_quote: string) => ({
  category: "source_excerpt",
  source_quote,
  presence: "",
  temporality: "",
  certainty: "",
  laterality: "",
  annotation_authority: "unverified",
  assessment_annotations: { category, presence: "present", temporality: "current", certainty: "confirmed", laterality: "" },
});

for (const [language, copy] of Object.entries(LOCALES)) {
  test(`a medicine the case names is stated, not denied (${language})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("uzcure.lang", l), language);
    const result = {
      ...PLAN_RESULT,
      medication_schedule: [],
      drug_interactions: [],
      case_facts: [excerpt("index_condition", "left total knee replacement six weeks ago"), excerpt("medication", QUOTE)],
    };
    await mockRehabApi(page, { job: planJob({ result }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const workspace = page.getByTestId("plan-workspace");
    await expect(workspace).toBeVisible();

    // The doctor is told the case names the medicine and why nothing is scheduled.
    const missing = workspace.locator("[data-med-missing]");
    await expect(missing).toHaveCount(1);
    await expect(missing).toContainText(QUOTE);
    // ...as the case assessment's reading, which nobody has verified, never as a record.
    const assessed = missing.locator("[data-med-missing-assessed]");
    await expect(assessed).toContainText(copy.planMedMissingAssessed);
    await expect(assessed).toContainText(QUOTE);
    await expect(missing.locator("[data-med-missing-recorded]")).toHaveCount(0);

    // The summary line speaks of the plan, and no line denies the medicine.
    await expect(workspace.locator("[data-plan-zero-note]")).toHaveText(copy.planZeroMedsInteractionsNotChecked);
    for (const denial of DENIALS) {
      await expect(workspace.getByText(denial, { exact: true })).toHaveCount(0);
    }
  });

  test(`a medicine an accepted record names is stated as the record's (${language})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("uzcure.lang", l), language);
    const recorded = "metformin 500 mg twice daily";
    const result = {
      ...PLAN_RESULT,
      medication_schedule: [],
      drug_interactions: [],
      case_facts: [
        excerpt("index_condition", "left total knee replacement six weeks ago"),
        { category: "medication", source_quote: recorded, presence: "present", temporality: "current", certainty: "confirmed", laterality: "", annotation_authority: "accepted_record", assessment_annotations: {} },
      ],
    };
    await mockRehabApi(page, { job: planJob({ result }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const workspace = page.getByTestId("plan-workspace");
    const missing = workspace.locator("[data-med-missing]");
    await expect(missing).toHaveCount(1);
    await expect(missing.locator("[data-med-missing-recorded]")).toHaveText(copy.planMedMissingBody.replace("{drugs}", recorded));
    await expect(missing.locator("[data-med-missing-assessed]")).toHaveCount(0);
    for (const denial of DENIALS) {
      await expect(workspace.getByText(denial, { exact: true })).toHaveCount(0);
    }
  });
}
