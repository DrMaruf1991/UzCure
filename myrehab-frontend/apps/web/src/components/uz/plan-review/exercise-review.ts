import type { ReviewDoseField, ReviewExercise } from "@/lib/plan-review-contract";
import type { LanguageCode } from "@/lib/i18n";
import { FITT_LABELS, text, type Dict, type FittField } from "./model";

export type ReviewFittField = FittField & { unit: ReviewDoseField["unit"] };
export function reviewDosePlaceholder(fields: FittField[], field: string, t: (key: string, fallback?: string) => string, language: LanguageCode): string | undefined {
  const dose = fields.find(item => item.field === field);
  if (!dose || dose.state === "stated") return undefined;
  if (dose.state === "missing") return t("planFittMissing");
  if (dose.state === "not_applicable") {
    const reason = dose.reason ? t(`planFittReason_${dose.reason}`, "") : "";
    return [t("planFittNa"), reason].filter(Boolean).join(" · ");
  }
  /* `not_stated_ok` (plan-review/1.2.0, UI-R2): blank and allowed to stay
     blank. Not a prompt, not a task: only a real `missing` asks the doctor. */
  void language;
  return undefined;
}

/** Project server semantics directly. In particular, do not run the legacy
 * pain-limit omission or infer applicability from whether a value is present. */
export function reviewDoseFields(exercise: Dict, review: ReviewExercise, t: (key: string, fallback?: string) => string): ReviewFittField[] {
  return Object.entries(review.dose).map(([field, dose]) => {
    const label = FITT_LABELS.find(([name]) => name === field);
    return {
      field,
      label: label ? t(label[1], label[2]) : t("planColDosage"),
      unit: dose.unit,
      state: dose.state,
      reason: dose.reason ?? undefined,
      // plan-review/1.2.0: every cell carries its value; nothing is read from the plan beside it.
      value: dose.value,
    };
  });
}

/** A field's display value is not an applicability decision. A reviewed
 * missing/NA/inherited field is represented in the explicit state list; a
 * stated null value resolves to the unchanged prescription in result. */
export function reviewPrescriptionValue(exercise: Dict, review: ReviewExercise | undefined, field: string): string {
  const dose = review?.dose[field];
  if (!dose) return text(exercise[field]);
  return dose.state === "stated" ? text(dose.value) : "";
}
