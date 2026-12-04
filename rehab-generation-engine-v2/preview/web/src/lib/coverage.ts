import type { JsonObject } from "../fixtures";
import { leafPaths, matchesAny, type Leaf } from "./fields";

/**
 * Which result paths each workstation section lays out. A section claims a path here only if it
 * renders it; the field-coverage test checks the rendered DOM, so a claim that is not honoured fails.
 * Every leaf no section claims is shown in the "Other recorded fields" panel.
 */
export function sectionPatterns(result: JsonObject): Record<string, string[]> {
  const phaseKeys = new Set<string>();
  for (const phase of Array.isArray(result.phases) ? result.phases : []) {
    if (phase && typeof phase === "object" && !Array.isArray(phase)) Object.keys(phase).forEach((key) => phaseKeys.add(key));
  }
  phaseKeys.delete("exercises");
  const diet = (result.diet_plan ?? {}) as JsonObject;
  const dietPresent = Object.values(diet).some((value) => (Array.isArray(value) ? value.length > 0 : Boolean(value)));
  return {
    context: ["plan_metadata.**", "output_language", "verdict", "decision", "abstention_reason"],
    attention: [
      "findings.**",
      "escalation_level",
      "escalation_reasons.**",
      "requires_doctor_review",
      "is_actionable",
      "__meta.artifact.exercise_drafts.**",
      "__meta.artifact.safety_awaiting_doctor.**",
      "__meta.artifact.doctor_review_proposals.**",
      "__meta.artifact.requires_verification_findings_review",
    ],
    clinical: [
      "case_facts.**",
      "uncertainty.**",
      "untranslated_terms.**",
      "omitted_sections.**",
      "__meta.safety.disclosed_absences.**",
      "__meta.safety.disclosure_provenance.**",
      "__meta.safety.clinical_gap_disclosures.**",
      "__meta.artifact.disclosure_provenance.**",
    ],
    goals: ["goals.**"],
    timeline: [...[...phaseKeys].map((key) => `phases.*.${key}.**`), "__meta.artifact.timeline.**"],
    exercises: ["phases.*.exercises.**", "__meta.exercise_provenance.**"],
    monitoring: ["reassessment.**"],
    medication: ["medication_schedule.**", "drug_interactions.**"],
    safety: ["safety_alerts.**", "__meta.artifact.safety_review.**"],
    diet: dietPresent ? ["diet_plan.**"] : [],
    evidence: [
      "claim_provenance.**",
      "__meta.safety.evidence_query_audit.**",
      "__meta.safety.evidence_need_routing.**",
      "__meta.safety.evidence_retrievals",
      "__meta.safety.evidence_ncbi_http_requests",
      "__meta.safety.evidence_ncbi_http_retries",
      "__meta.safety.evidence_ncbi_http_429s",
      "__meta.safety.evidence_ncbi_http_accounting_complete",
      "__meta.safety.evidence_ncbi_http_accounting_scope",
    ],
    media: ["__meta.safety.media_bindings.**"],
    review: ["actions.**", "ai_disclosure.**", "__meta.**"],
  };
}

/** Result leaves no section lays out: the "Other recorded fields" panel. */
export function otherLeaves(result: JsonObject): Leaf[] {
  const patterns = Object.values(sectionPatterns(result)).flat();
  return leafPaths(result).filter((leaf) => !matchesAny(patterns, leaf.path));
}

/** Keys of `__meta.safety` that other sections lay out; the review section's generation record skips them. */
export const SAFETY_KEYS_SHOWN_ELSEWHERE = [
  "disclosed_absences",
  "disclosure_provenance",
  "clinical_gap_disclosures",
  "evidence_query_audit",
  "evidence_need_routing",
  "evidence_retrievals",
  "evidence_ncbi_http_requests",
  "evidence_ncbi_http_retries",
  "evidence_ncbi_http_429s",
  "evidence_ncbi_http_accounting_complete",
  "evidence_ncbi_http_accounting_scope",
  "media_bindings",
] as const;

/** Keys of `__meta.artifact` that other sections lay out. */
export const ARTIFACT_KEYS_SHOWN_ELSEWHERE = [
  "timeline",
  "exercise_drafts",
  "safety_awaiting_doctor",
  "disclosure_provenance",
  "safety_review",
  "doctor_review_proposals",
  "requires_verification_findings_review",
] as const;
