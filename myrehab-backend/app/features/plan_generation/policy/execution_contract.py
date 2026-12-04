"""Executable workflow choices from the signed policy, without clinical rules."""
from dataclasses import dataclass

from .bundle import PolicyBundleError, VersionedPolicyBundle


@dataclass(frozen=True)
class ExecutionContract:
    minimum_evidence: bool = False
    allow_empty_external_pack: bool = False
    repair_operations: int = 1
    doctor_proposals: bool = False
    explicit_need_states: bool = False

    @classmethod
    def from_bundle(cls, bundle: VersionedPolicyBundle):
        evidence = bundle.evidence_source_requirements
        delivery = bundle.delivery_signoff_requirements
        mode = evidence.get("external_search_mode", "all_planned")
        if mode not in {"all_planned", "required_only"}:
            raise PolicyBundleError("Unknown external_search_mode")
        repair = evidence.get("max_repair_operations", 1)
        if type(repair) is not int or repair not in {0, 1}:
            raise PolicyBundleError("max_repair_operations must be 0 or 1")
        recheck = evidence.get("max_recheck_operations", repair)
        if type(recheck) is not int or recheck != repair:
            raise PolicyBundleError("A repair requires exactly one independent recheck")
        empty = evidence.get("allow_empty_external_pack", False)
        if type(empty) is not bool:
            raise PolicyBundleError("allow_empty_external_pack must be a boolean")
        logical_calls = delivery.get("logical_llm_calls", 3)
        if type(logical_calls) is not int or logical_calls != 3:
            raise PolicyBundleError("The generation contract has exactly three logical stages")
        generation_mode = delivery.get("generation_mode")
        if generation_mode not in {None, "clinician_draft_with_review"}:
            raise PolicyBundleError("Unknown generation_mode")
        doctor_proposals = generation_mode == "clinician_draft_with_review"
        if doctor_proposals and repair != 0:
            raise PolicyBundleError("Clinician-draft generation does not dispatch repair or recheck calls")
        if empty and not doctor_proposals:
            raise PolicyBundleError("Evidence gaps require the clinician-draft review contract")
        needs = evidence.get("evidence_need_contract", "legacy")
        if needs not in {"legacy", "typed-v1"}:
            raise PolicyBundleError("Unknown evidence_need_contract")
        if needs == "typed-v1" and mode != "required_only":
            raise PolicyBundleError("Typed evidence needs require required-only retrieval")
        return cls(mode == "required_only", empty, repair, doctor_proposals, needs == "typed-v1")
