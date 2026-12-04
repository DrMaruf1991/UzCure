/* ONE TABLE FOR EACH CONTROLLED VOCABULARY, read by every screen that shows one.
   It lived in the doctor's plan-review model, so the patient's prescription
   helper (lib/prescription.ts) never used it and printed the raw English code:
   an Uzbek patient read "Tomon: left", "Tayanch: PWB" (workstream N, 2026-10-09;
   guard scripts/test-patient-prescription-vocabulary.cjs). */

/**
 * Three exercise attributes are controlled vocabularies, not prose.
 *
 * entities.py declares laterality as left|right|bilateral, assistance_level as
 * independent|supervised|assisted|dependent and weight_bearing as the
 * abbreviations NWB|PWB|WBAT|FWB. The engine emits them in English, and the
 * screen translated the label while printing the value untouched — so a
 * Russian plan read "Сторона: right" and an Uzbek one "Yordam: independent",
 * 36 times per plan.
 *
 * intensity is deliberately absent here: it is free text ("moderate",
 * "RPE 11-13"), so there is nothing to look up. The prose fields are absent for
 * the same reason — they are already written in the patient's language and
 * translating them here would overwrite clinical content.
 *
 * A value outside its vocabulary is shown exactly as received. Blanking it
 * would hide a prescription, and guessing at it would invent one.
 */
export const VALUE_LABELS: Readonly<Record<string, Readonly<Record<string, { key: string; fallback: string }>>>> = {
  laterality: {
    left: { key: "planExValLeft", fallback: "Left side" },
    right: { key: "planExValRight", fallback: "Right side" },
    bilateral: { key: "planExValBilateral", fallback: "Both sides" },
  },
  assistance_level: {
    independent: { key: "planExValIndependent", fallback: "Independently" },
    supervised: { key: "planExValSupervised", fallback: "Supervised" },
    assisted: { key: "planExValAssisted", fallback: "With assistance" },
    dependent: { key: "planExValDependent", fallback: "Fully assisted" },
  },
  /* The schema's enum is exactly Caution | OK | Block. It reached the screen
     as the raw English word in every language, and "Block" — the one that
     means do not proceed — was styled the same as a caution because the tone
     test looked for words ("major", "critical", "high") the enum never uses. */
  interaction_severity: {
    block: { key: "planSevBlock", fallback: "Do not proceed" },
    caution: { key: "planSevCaution", fallback: "Caution" },
    ok: { key: "planSevOk", fallback: "No conflict" },
  },
  /* Where an interaction came from (entities.py DrugInteraction.source:
     "deterministic" | "ai_extension"). It reached the screen as the raw code —
     "Source: ai_extension" on the deployed staging plan. */
  interaction_source: {
    deterministic: { key: "planIntSrcDeterministic", fallback: "Medication rules check" },
    ai_extension: { key: "planIntSrcAi", fallback: "AI-suggested — confirm against the medication record" },
  },
  weight_bearing: {
    nwb: { key: "planExValNwb", fallback: "No weight on the limb" },
    pwb: { key: "planExValPwb", fallback: "Partial weight only" },
    wbat: { key: "planExValWbat", fallback: "As much weight as tolerated" },
    fwb: { key: "planExValFwb", fallback: "Full weight allowed" },
  },
};

/** Look a vocabulary value up; anything unrecognised is returned untouched. */
export function attributeValueLabel(
  t: (key: string, fallback?: string) => string,
  field: string,
  value: string,
): string {
  if (field === "stop_if_pain_exceeds") return value + "/10";
  const vocabulary = VALUE_LABELS[field];
  if (!vocabulary) return value;
  const entry = vocabulary[value.trim().toLowerCase()];
  return entry ? t(entry.key, entry.fallback) : value;
}
