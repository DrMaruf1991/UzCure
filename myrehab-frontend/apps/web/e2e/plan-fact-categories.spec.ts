import { expect, test } from "@playwright/test";
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from "./fixtures/rehab-generation";
import en from "../src/locales/en.json";
import ru from "../src/locales/ru.json";
import uz from "../src/locales/uz.json";
import uzCyrl from "../src/locales/uz-Cyrl.json";
import type { PlanCondition } from "../src/lib/plan-condition";

/* CASE FACTS ARE GROUPED BY THE ENGINE'S CODE, NAMED IN THE DOCTOR'S LANGUAGE,
 * AND SAY WHOSE READING THE CODE IS.
 *
 * The engine files each fact under a code from a closed list (backend
 * fact_categories.py, the International Patient Summary sections). The screen
 * used to guess a group from free English words with a keyword table, so every
 * Russian or Uzbek category fell to "Other findings". Here each code lands
 * under its own translated heading, a category from before the codes lands
 * under Other findings, and no quote is lost.
 *
 * Since backend 59eb4abf (fact_authority.py doctor_source_facts) an excerpt the
 * case assessment extracted arrives as `category: "source_excerpt"`,
 * `annotation_authority: "unverified"`, with the assessment's code under
 * `assessment_annotations`; only the quotation was checked against the case
 * text. Web d1481820 then put every such excerpt in one "Source excerpts"
 * group and dropped its code. The code stays on the screen, and the screen
 * says it is the assessment's unverified reading; a fact from an accepted
 * structured record keeps its own code and is marked as one. */
const LOCALES = { en, ru, uz, "uz-Cyrl": uzCyrl } as const;

/** An extracted excerpt, exactly as the engine writes it (doctor_source_facts). */
const excerpt = (category: string, source_quote: string, temporality = "current") => ({
  category: "source_excerpt",
  source_quote,
  presence: "",
  temporality: "",
  certainty: "",
  laterality: "",
  annotation_authority: "unverified",
  assessment_annotations: { category, presence: "present", temporality, certainty: "confirmed", laterality: "" },
});

const FACTS = [
  // The assessment read the onset as historical: that timing is unverified and is not stated.
  excerpt("index_condition", "ischaemic stroke six weeks ago", "historical"),
  excerpt("medication", "apixaban 5 mg twice daily"),
  excerpt("functional_status", "walks 20 m with a frame"),
  // A fact from an accepted structured record keeps its own code and authority.
  { category: "vital_sign", source_quote: "resting heart rate 82", presence: "present", temporality: "current", certainty: "confirmed", laterality: "", annotation_authority: "accepted_record", assessment_annotations: {} },
  excerpt("demographics", "64-year-old woman"),
  // A plan stored before the codes and the marker: its free-text category is kept, as Other.
  { category: "fracture mechanism", source_quote: "fell from a chair at home" },
];

for (const [language, copy] of Object.entries(LOCALES)) {
  test(`case facts are grouped by code under translated headings (${language})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("myrehab_lang", l), language);
    await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, case_facts: FACTS } }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.locator("[data-expand-all]").click();
    const context = page.locator("[data-clinical-context]");
    const groups = context.locator("[data-context-group]");
    const expected: Array<[string, string, string, "unverified" | "accepted_record"]> = [
      ["index_condition", copy.planCtx_diagnosis, "ischaemic stroke six weeks ago", "unverified"],
      ["medication", copy.planCtx_medication, "apixaban 5 mg twice daily", "unverified"],
      ["functional_status", copy.planCtx_function, "walks 20 m with a frame", "unverified"],
      ["vital_sign", copy.planFactCat_vitalSign, "resting heart rate 82", "accepted_record"],
      ["demographics", copy.planFactCat_demographics, "64-year-old woman", "unverified"],
      ["other", copy.planCtx_other, "fell from a chair at home", "unverified"],
    ];
    for (const [id, heading, quote, authority] of expected) {
      const group = context.locator(`[data-context-group="${id}"]`);
      await expect(group, id).toHaveCount(1);
      await expect(group).toContainText(heading);
      await expect(group).toContainText(quote);
      // Whose reading the code is, per row.
      await expect(group.locator(`[data-context-authority="${authority}"]`).filter({ hasText: quote }), `${id} authority`).toHaveCount(1);
    }
    await expect(groups).toHaveCount(expected.length);
    // Reading order follows the code list: the patient first, then the condition.
    const order = await groups.evaluateAll((nodes) => nodes.map((node) => node.getAttribute("data-context-group")));
    expect(order).toEqual(["demographics", "index_condition", "medication", "vital_sign", "functional_status", "other"]);

    // The unverified reading is said once, in the doctor's language; only the
    // accepted record is marked as one, and nothing unverified is.
    await expect(context.locator("[data-context-unverified]")).toHaveCount(1);
    await expect(context.locator("[data-context-unverified]")).toHaveText(copy.planCtxInterpretationUnverified);
    await expect(context.locator("[data-context-accepted]")).toHaveCount(1);
    await expect(context.locator('[data-context-group="vital_sign"] [data-context-accepted]')).toHaveText(copy.planCtxAcceptedRecord);
    // The assessment's own timing ("historical") is not stated as a finding.
    await expect(context.locator('[data-context-group="index_condition"]')).not.toContainText(copy.planCtxPast);

    // And the screen states that nothing of the facts was lost.
    const root = page.getByTestId("plan-workspace");
    await expect.poll(async () => (JSON.parse((await root.getAttribute("data-plan-condition")) ?? "null") as PlanCondition | null)?.lost ?? ["unstated"]).toEqual([]);
  });
}
