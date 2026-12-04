import type { Json, JsonObject } from "../fixtures";

/** Everything in the result that asks the doctor for a decision before approval. */
export interface AttentionItem {
  id: string;
  kind: "finding" | "escalation" | "timeline" | "acute_review" | "safety_awaiting" | "proposal" | "exercise_draft" | "verification_findings";
  path: string;
}

const obj = (value: Json | undefined): JsonObject =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as JsonObject) : {};

export function attentionItems(result: JsonObject): AttentionItem[] {
  const items: AttentionItem[] = [];
  const findings = Array.isArray(result.findings) ? result.findings : [];
  findings.forEach((finding, index) => {
    const id = String(obj(finding).finding_id ?? index);
    items.push({ id: `finding:${id}:${index}`, kind: "finding", path: `findings.${index}` });
  });
  const reasons = Array.isArray(result.escalation_reasons) ? result.escalation_reasons : [];
  reasons.forEach((reason, index) => {
    items.push({ id: `escalation:${String(obj(reason).code ?? index)}:${index}`, kind: "escalation", path: `escalation_reasons.${index}` });
  });
  const artifact = obj(obj(result.__meta).artifact);
  if (obj(artifact.timeline).state === "AWAITING_DOCTOR") {
    items.push({ id: "timeline", kind: "timeline", path: "__meta.artifact.timeline" });
  }
  if (obj(artifact.safety_review).activation_review_required === true) {
    items.push({ id: "acute_review", kind: "acute_review", path: "__meta.artifact.safety_review" });
  }
  for (const [key, kind] of [
    ["safety_awaiting_doctor", "safety_awaiting"],
    ["doctor_review_proposals", "proposal"],
    ["exercise_drafts", "exercise_draft"],
  ] as const) {
    for (const path of Object.keys(obj(artifact[key]))) {
      items.push({ id: `${kind}:${path}`, kind, path: `__meta.artifact.${key}.${path}` });
    }
  }
  if (artifact.requires_verification_findings_review === true) {
    items.push({ id: "verification_findings", kind: "verification_findings", path: "__meta.artifact.requires_verification_findings_review" });
  }
  return items;
}
