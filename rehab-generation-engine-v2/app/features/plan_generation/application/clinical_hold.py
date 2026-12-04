"""A source-attributed clinical HOLD projection, separate from operator metadata.

This validates source membership, not clinical entailment. Interpretations are
labelled as assessment output; absent or invented citations establish nothing.
It cannot alter the deterministic disposition or authorize plan delivery.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

from .llm_functions import validate_assessed_fact_source_quotes


@dataclass(frozen=True)
class HoldSourceEvidence:
    source_id: str
    source_quote: str


@dataclass
class ClinicalHoldDetail:
    rule_id: str
    state: str
    source_ids: list[str]
    patient_specific_concern: str | None = None
    # T4: whether the concern's words carry their own verbatim quotation
    # ("verified"), carry one the source does not contain ("unverified": the
    # words are kept, grounded by the finding's verified supporting_evidence),
    # or were not stated ("").
    concern_citation: str = ""
    supporting_evidence: list[HoldSourceEvidence] = field(default_factory=list)
    urgency: str | None = None
    required_action: str | None = None
    reassessment_criteria: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    field_evidence: dict[str, list[HoldSourceEvidence]] = field(default_factory=dict)
    withheld_fields: list[dict[str, str]] = field(default_factory=list)
    interpretation_status: str = "assessment_with_source_attribution"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def project_clinical_hold_details(
    assessment: Mapping[str, Any],
    *,
    source_texts: Mapping[str, str],
    policy_text: str,
) -> list[ClinicalHoldDetail]:
    """Project supplied explanations, retaining exact case/policy citations.

    Existing assessments without this optional contract return explicit unknowns.
    Invalid quotations are withheld without paying to repair an already held case.
    Guidance can interpret governed policy plus case evidence; no urgency is
    assigned by Python from a rule id, state, or generic HOLD status.
    """
    sources = {**source_texts, "policy_bundle": policy_text}
    result: list[ClinicalHoldDetail] = []
    for finding in assessment.get("acute_findings") or []:
        if not isinstance(finding, Mapping) or finding.get("state") == "ABSENT":
            continue
        item = ClinicalHoldDetail(
            rule_id=str(finding.get("rule_id") or ""),
            state=str(finding.get("state") or "UNCERTAIN"),
            source_ids=[
                str(value) for value in finding.get("source_ids") or [] if value in source_texts
            ],
            missing_information=[str(value) for value in finding.get("missing_information") or []],
        )
        details = finding.get("hold_details") or {}
        if not isinstance(details, Mapping):
            details = {}

        def evidence(value: Any, path: str) -> HoldSourceEvidence | None:
            if not isinstance(value, Mapping) or validate_assessed_fact_source_quotes(
                [value], sources
            ):
                item.withheld_fields.append(
                    {
                        "field": path,
                        "reason": "The supplied source does not contain this supporting quotation.",
                    }
                )
                return None
            accepted = HoldSourceEvidence(str(value["source_id"]), str(value["source_quote"]))
            if accepted not in item.supporting_evidence:
                item.supporting_evidence.append(accepted)
            item.field_evidence.setdefault(path, []).append(accepted)
            return accepted

        def explanation(value: Any, path: str) -> str | None:
            if (
                not isinstance(value, Mapping)
                or not isinstance(value.get("text"), str)
                or not value["text"].strip()
            ):
                item.withheld_fields.append(
                    {
                        "field": path,
                        "reason": "The assessment did not establish this information.",
                    }
                )
                return None
            return str(value["text"]) if evidence(value, path) else None

        for index, value in enumerate(details.get("supporting_evidence") or []):
            evidence(value, f"supporting_evidence[{index}]")
        # THE CONCERN KEEPS ITS WORDS (T4). Its words are what the doctor decides
        # on; a quotation the source does not contain withheld them with it, so a
        # blocking acute concern reached the doctor with no words (staging tka
        # 8b29f360, current_orthostatic_dizziness). The words stay, marked; the
        # finding's own verified supporting_evidence grounds them.
        concern = details.get("patient_specific_concern")
        item.patient_specific_concern = explanation(concern, "patient_specific_concern")
        if item.patient_specific_concern is not None:
            item.concern_citation = "verified"
        elif isinstance(concern, Mapping) and isinstance(concern.get("text"), str) and concern["text"].strip():
            item.patient_specific_concern = str(concern["text"])
            item.concern_citation = "unverified"
        for key in ("urgency", "required_action"):
            setattr(item, key, explanation(details.get(key), key))
        criteria = details.get("reassessment_criteria") or []
        if not criteria:
            item.withheld_fields.append(
                {
                    "field": "reassessment_criteria",
                    "reason": "The assessment did not establish this information.",
                }
            )
        for index, value in enumerate(criteria):
            text = explanation(value, f"reassessment_criteria[{index}]")
            if text is not None:
                item.reassessment_criteria.append(text)
        if not item.supporting_evidence:
            item.withheld_fields.append(
                {
                    "field": "supporting_evidence",
                    "reason": "The assessment supplied no validated supporting quotation.",
                }
            )
        result.append(item)
    return result
