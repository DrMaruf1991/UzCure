import { fill, type LanguageCode, type Translate } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";
import { isPlanVerdict, type PlanVerdict } from "@/lib/plan-verdicts";
import { RETIRED_PLAN_FIELDS } from "@/lib/retired-plan-fields";
import { withheldFromField, withheldReasonLabel } from "@/lib/withheld-reason-label";

// A verdict is the one thing that decides whether this plan can be acted on,
// so it is said in words and carries its own tone rather than being printed
// as the raw enum next to an unrelated progress step.
const VERDICT_COPY: Record<PlanVerdict, [string, string, string]> = {
  proceed: ['planVerdictProceed', 'Proceed', 'is-success'],
  caution: ['epTagCaution', 'Caution', 'is-warning'],
  contraindicated: ['planVerdictContra', 'Contraindicated', 'is-danger'],
  insufficient_information: ['planVerdictInsufficient', 'Insufficient information', 'is-warning'],
  evidence_unavailable: ['planAbstainEvidence', 'Required evidence is unavailable', 'is-warning'],
  technical_interruption: ['planVerdictTechnical', 'Stopped for a technical reason', 'is-warning'],
};

/**
 * Escalation reasons, said in words.
 *
 * These arrived as [{code: 'caution_verdict', count: null, total: null,
 * verdict: null}] and went through the generic <Value> dumper, which printed
 * the raw enum above three rows reading "Not recorded" — the single worst
 * thing on this screen, and the first thing a doctor saw above the plan.
 *
 * The backend schema states the contract this implements: "The frontend
 * renders `code` via its own trilingual i18n table; `count`/`total` feed
 * interpolation." It was never built. Every code _build_escalation_reasons
 * and the plan self-check can emit is here; an unrecognised one still says
 * something true rather than nothing. A code whose sentence counts `count`
 * is a counted message family in the corpus (COUNTED, lib/i18n/counted.ts,
 * root CG): its fallback here is empty because the phrase has no one form.
 */
const ESCALATION_COPY: Record<string, [string, string]> = {
  plan_withheld: ['escPlanWithheld', 'Plan withheld: {verdict}'],
  allergy_hit: ['escAllergyHit', ''],
  pregnant: ['escPregnant', 'Pregnancy requires clinician review'],
  caution_verdict: ['escCautionVerdict', 'The pipeline returned a caution verdict'],
  block_ddi: ['escBlockDdi', ''],
  exercise_contraindication: ['escExerciseContra', ''],
  invented_fraction_exceeded: ['escInventedFraction', 'Too many exercises were generated outside the registry'],
  invented_without_video: ['escInventedNoVideo', 'Generated exercises without a demonstration video: {n}'],
  ungrounded_invention_withheld: ['escUngroundedWithheld', ''],
  operated_side_mismatch: ['escOperatedSide', 'The operated side does not match the case history'],
  fabricated_patient_data: ['escFabricatedData', ''],
  medication_omitted: ['escMedicationOmitted', 'A medication from the case history is missing from the plan'],
  stopped_medication_scheduled: ['escStoppedMedScheduled', 'A stopped medication is scheduled in the plan'],
  weight_bearing_exceeded: ['escWeightBearing', 'The weight-bearing prescription exceeds what was authorised'],
  language_inconsistent: ['escLanguageInconsistent', 'The plan mixes languages and needs review'],
  ai_generated_review_required: ['escAiReviewRequired', 'AI-generated: clinician review required'],
  segmentation_fell_back: ['escSegmentationFallback', 'Plan assembly fell back to a simpler strategy'],
  budget_exceeded: ['escBudgetExceeded', 'The generation exceeded its compute budget'],
  clinical_context_requires_clinician_input: ['escClinicalContextInput', ''],
  case_claim_not_independently_entailed: ['escClaimNotEntailed', ''],
  evidence_source_without_pmids: ['escEvidenceNoPmids', 'An evidence source carries no PubMed identifiers'],
  invalid_grounding_source: ['escInvalidGrounding', 'A cited source is not a valid grounding source'],
  pmid_not_in_retrieved_passages: ['escPmidNotRetrieved', 'A cited PubMed identifier was not among the retrieved passages'],
  provider_marked_unsupported: ['escProviderUnsupported', 'The model marked part of its own output as unsupported'],
  unverifiable_claim_withheld: ['escUnverifiableWithheld', ''],
  verifier_cited_undeclared_evidence: ['escVerifierUndeclared', 'The verifier cited evidence that was not declared'],
  derived_channel_declared: ['escDerivedChannel', 'A derived evidence channel was declared'],
  external_channel_not_declared: ['escExternalChannel', 'An external evidence channel was used without being declared'],
  fact_source_quote: ['escFactSourceQuote', 'A stated fact could not be matched to its source quote'],
  MODEL_PROPOSED_DISPOSITION: ['escModelProposedDisposition', 'The model proposed a clinical disposition that a clinician must make'],
  record_case_conflict: ['planWhyRecordConflict', 'The patient record and the case history describe different episodes.'],
  pregnancy_unconfirmed: ['planWhyPregnancy', 'Pregnancy status is unconfirmed for this patient.'],
  /* Emitted by the backend but rendered raw on staging until 30 Sep 2026
     ("Flagged for review: acute_activation_review" on the verdict line). */
  acute_activation_review: ['escAcuteActivationReview', 'Possible current acute condition flagged for doctor review'],
  safety_section_awaiting_doctor: ['escSafetySectionAwaiting', ''],
  plan_self_check_failed: ['escPlanSelfCheckFailed', ''],
  /* v2 (candidate_runner.py:481, :556; doctor_draft.DRAFT_ESCALATION_CODE):
     generation ended as a doctor draft the doctor must write. Rendered raw
     ("Flagged for review: generation_draft_awaiting_doctor") before. */
  generation_draft_awaiting_doctor: ['escGenerationDraftAwaitingDoctor', 'No plan could be completed: this is a draft for you to write before approval'],
  /* v2 (worker.py:2136, NEVER-FAIL d30): the patient record left this clinic
     during generation; the plan is kept, linked to no patient. */
  plan_patient_unavailable: ['escPlanPatientUnavailable', 'The patient record is no longer available in this clinic; this plan cannot be delivered to anyone'],
};

const COUNTED = new Set(['allergy_hit', 'block_ddi', 'exercise_contraindication', 'ungrounded_invention_withheld', 'fabricated_patient_data', 'clinical_context_requires_clinician_input', 'case_claim_not_independently_entailed', 'unverifiable_claim_withheld', 'safety_section_awaiting_doctor', 'plan_self_check_failed']);

/* Reasons that point at the clinical-context list the clinic removed from the
   plan screen (2026-09-25): saying "2 clinical context finding(s) need review"
   would send the doctor to content that is no longer shown. */
const NOT_SHOWN = new Set(['clinical_gaps_disclosed', 'case_obligation_uncovered']);

export function formatPlanEscalations(reasons: readonly unknown[], t: Translate, lang: LanguageCode): string[] {
return reasons
  .map((reason) => {
    const fields = (reason && typeof reason === 'object' ? reason : {}) as Record<string, unknown>;
    const code = (typeof reason === 'string' ? reason : String(fields.code ?? '')).trim();
    if (!code || NOT_SHOWN.has(code) || withheldFromField(code, RETIRED_PLAN_FIELDS)) return '';
    const withheldLabel = withheldReasonLabel(code, t);
    if (withheldLabel) return withheldLabel;
    const entry = ESCALATION_COPY[code];
    const reasonVerdict = String(fields.verdict ?? '');
    // An unrecognised code is named as it arrived, never respelled as words
    // and never dropped: a reason the pipeline raised stays on the safety list.
    if (entry && COUNTED.has(code)) return counted(t, lang, entry[0], Number(fields.count ?? 0)).trim();
    return fill(entry ? t(entry[0], entry[1]) : t('escUnknownReason', 'Flagged for review: {code}'), {
      code,
      n: String(fields.count ?? ''),
      total: String(fields.total ?? ''),
      verdict: isPlanVerdict(reasonVerdict) ? t(VERDICT_COPY[reasonVerdict][0], VERDICT_COPY[reasonVerdict][1]) : reasonVerdict,
    }).trim();
  })
  .filter(Boolean);
}
