/**
 * The case-fact categories, as codes, and where each is shown.
 *
 * The engine files every assessed fact under one code from a closed list
 * (backend app/features/plan_generation/domain/fact_categories.py, the HL7
 * FHIR International Patient Summary sections). The review screen groups the
 * facts by that code and names the group from the locale files. Before, the
 * category was free English text and the screen guessed a group from it with
 * a keyword table, so every Russian or Uzbek category fell to "Other".
 *
 * This list must equal the engine's: scripts/check-plan-payload-coverage.mjs
 * reads both and fails when they differ. A fact whose category is not a code
 * (a plan stored before the codes existed) is shown under "Other findings";
 * nothing is dropped. `identifier` never reaches the screen: the engine
 * withholds such facts before any downstream stage.
 *
 * Where a fact's code is, and whose reading it is: `readCaseFact` below.
 */
export const FACT_CATEGORY_CODES = [
  "demographics",
  "index_condition",
  "comorbidity",
  "past_problem",
  "allergy",
  "medication",
  "immunization",
  "diagnostic_result",
  "vital_sign",
  "procedure",
  "medical_device",
  "functional_status",
  "alert",
  "plan_of_care",
  "patient_story",
  "social_history",
  "pregnancy",
  "advance_directive",
  "identifier",
] as const;

export type FactCategory = (typeof FACT_CATEGORY_CODES)[number];

/** Locale key and English fallback for each group, in reading order. */
export const FACT_CATEGORY_LABELS: Readonly<Record<FactCategory, readonly [string, string]>> = {
  demographics: ["planFactCat_demographics", "Age and sex"],
  index_condition: ["planCtx_diagnosis", "Diagnosis"],
  comorbidity: ["planCtx_comorbidity", "Comorbidities"],
  past_problem: ["planFactCat_pastProblem", "Past conditions"],
  allergy: ["planCtx_allergy", "Allergies"],
  medication: ["planCtx_medication", "Medications"],
  immunization: ["planFactCat_immunization", "Immunizations"],
  diagnostic_result: ["planCtx_investigation", "Investigations and measurements"],
  vital_sign: ["planFactCat_vitalSign", "Vital signs"],
  procedure: ["planCtx_procedure", "Procedures and history"],
  medical_device: ["planFactCat_medicalDevice", "Medical devices and aids"],
  functional_status: ["planCtx_function", "Function and mobility"],
  alert: ["planCtx_safety", "Precautions and restrictions"],
  plan_of_care: ["planFactCat_planOfCare", "Care already planned"],
  patient_story: ["planCtx_goal", "Goals stated in the case"],
  social_history: ["planCtx_social", "Home and social context"],
  pregnancy: ["planFactCat_pregnancy", "Pregnancy"],
  advance_directive: ["planFactCat_advanceDirective", "Advance directives"],
  identifier: ["planCtx_other", "Other findings"],
};

export const OTHER_FACTS: readonly [string, string] = ["planCtx_other", "Other findings"];

export function isFactCategory(value: string): value is FactCategory {
  return (FACT_CATEGORY_CODES as readonly string[]).includes(value);
}

/**
 * WHAT A CASE FACT IS FILED UNDER, AND ON WHOSE READING
 * (backend app/features/plan_generation/application/fact_authority.py).
 *
 * A fact the case assessment extracted arrives as a source excerpt:
 * `category: "source_excerpt"`, `annotation_authority: "unverified"`, and the
 * assessment's reading of it (its code, presence, timing, certainty) under
 * `assessment_annotations`. The quotation was checked word for word against
 * the submitted text; the reading was not. A fact from an accepted structured
 * record carries `annotation_authority: "accepted_record"` and its own code
 * and qualifiers. A fact stored before the marker existed carries its code on
 * the row and no marker; the backend reads a missing marker as unverified
 * (entities.py CaseFact), and so does this.
 *
 * Every fact is shown under its code, whoever read it, and the screen says
 * whose reading an unverified one is: the code is never dropped (the plan
 * screen shows the IPS categories), and an unverified reading is never
 * presented as an accepted record.
 */
export type CaseFactReading = {
  /** The category as read, verbatim: a code, or free text on a plan stored
      before the codes. */
  code: string;
  /** The group the fact is shown under: its code, or "other" for a category
      that is not a code (and for `identifier`, which the engine withholds). */
  group: FactCategory | "other";
  /** True only for a fact from an accepted structured record. */
  accepted: boolean;
  /** The reading's qualifiers: the record's own when accepted, otherwise the
      case assessment's, which nobody has verified. */
  presence: string;
  temporality: string;
  certainty: string;
};

/* A medicine the reading says the patient does NOT take is not a medicine to
   schedule or compare. The engine's presence vocabulary is present | negated |
   unknown (backend llm_functions.py _PRESENCE); "absent" is the
   accepted-record spelling this screen has always honoured. Readers filtered
   "absent" alone, so every negated medicine ("no anticoagulant") was listed as
   an unscheduled one (FE-1). */
const NOT_PRESENT: ReadonlySet<string> = new Set(["negated", "absent"]);

/** The fact names a medicine the patient is not stated NOT to take. */
export function namesMedicineTaken(fact: Readonly<Record<string, unknown>>): boolean {
  const reading = readCaseFact(fact);
  return reading.group === "medication" && !NOT_PRESENT.has(reading.presence.toLowerCase());
}

export function readCaseFact(fact: Readonly<Record<string, unknown>>): CaseFactReading {
  const accepted = fact.annotation_authority === "accepted_record";
  const annotations = fact.assessment_annotations;
  const annotated =
    !accepted &&
    !!annotations &&
    typeof annotations === "object" &&
    !Array.isArray(annotations) &&
    Object.values(annotations).some((value) => typeof value === "string" && value.trim() !== "");
  const reading = annotated ? (annotations as Readonly<Record<string, unknown>>) : fact;
  const word = (key: string): string => {
    const value = reading[key];
    return typeof value === "string" ? value.trim() : "";
  };
  const code = word("category");
  return {
    code,
    group: isFactCategory(code) && code !== "identifier" ? code : "other",
    accepted,
    presence: word("presence"),
    temporality: word("temporality"),
    certainty: word("certainty"),
  };
}
