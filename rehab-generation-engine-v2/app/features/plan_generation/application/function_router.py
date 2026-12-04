"""The three layers every generation runs, and the one repair inside layer 3.

    LAYER 1  assess    always
    LAYER 2  author    always
    LAYER 3  verify    always, plus at most one bounded repair of its own
                       repairable rejections

There is no routing decision left about WHICH layers run, because the answer is
always all three. What this module still decides is what happens after layer 3
speaks: whether anything it rejected can be repaired at all, and which paths.

Assessment is unconditional. It was once routed around for a case whose
structured record looked complete, which made the acute-risk stage — the only
one there is — skippable exactly for the patients whose records read most
confidently.

Query planning is gone as a separate call: naming the literature a set of facts
requires IS the reading layer 1 already does. Compiling queries from term tables
instead would be clinical judgement written as a lookup nobody signed.

This module holds no clinical data — no drug list, no threshold, no condition
table, no query vocabulary. It counts what it was given.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_VERDICTS,
    LOGICAL_LAYERS,
    MAX_BOUNDED_REPAIRS,
    LLMFunction,
)

# A claim the verifier could not stand behind is repairable when a corrected
# version could still be grounded in what was already supplied. A contradiction
# is not: the author asserted something the evidence opposes, and rewriting it
# would be a second opinion rather than a repair.
REPAIRABLE_VERDICTS: frozenset[str] = frozenset(
    {
        "UNSUPPORTED",
        "NOT_APPLICABLE",
        "PATIENT_FACT_MISMATCH",
        "REGISTRY_MISMATCH",
        "LANGUAGE_MEANING_ERROR",
    }
)
UNREPAIRABLE_VERDICTS: frozenset[str] = frozenset(
    {"CONTRADICTED", "INSUFFICIENT_INFORMATION", "POLICY_VIOLATION"}
)
assert set(ARTIFACT_VERDICTS) == REPAIRABLE_VERDICTS | UNREPAIRABLE_VERDICTS | {"SUPPORTED"}


@dataclass(frozen=True)
class StructuredDataAssessment:
    """How much of the canonical patient artifact is actually populated.

    Counted, not judged: the caller passes what the artifact holds and this
    object says whether the author can work from structure alone or whether the
    narrative has to be extracted first.
    """

    has_diagnosis: bool
    has_body_region: bool
    has_laterality: bool
    medication_count: int
    allergy_count: int
    comorbidity_count: int
    contraindication_count: int
    has_functional_status: bool
    narrative_words: int
    unresolved_contradictions: int
    missing_critical_information: int

    @property
    def structured_fields_present(self) -> int:
        return sum(
            (
                self.has_diagnosis,
                self.has_body_region,
                self.has_laterality,
                self.medication_count > 0,
                self.allergy_count > 0,
                self.comorbidity_count > 0,
                self.contraindication_count > 0,
                self.has_functional_status,
            )
        )


@dataclass(frozen=True)
class RoutingDecision:
    functions: tuple[LLMFunction, ...]
    reasons: dict[str, str]
    logical_stage_count: int

    def calls(self, function: LLMFunction) -> bool:
        return function in self.functions

    @property
    def exceeds_target(self) -> bool:
        """Always False, and it is a structural fact rather than a hope.

        There are three layers and no fourth to exceed them with. Kept as a
        property because callers log it, and because a future change that added
        a layer would make it true and fail the test that asserts it cannot be.
        """
        return self.logical_stage_count > LOGICAL_LAYERS

    def as_log_fields(self) -> str:
        return (
            f"layers={[f.value for f in self.functions]} "
            f"logical_layers={self.logical_stage_count} "
            f"ceiling={LOGICAL_LAYERS} "
            f"exceeds_target={self.exceeds_target}"
        )


# A case is structured enough to author from when the diagnosis and the body
# region are known — without them there is nothing to select exercises for —
# and when nothing critical is missing or contradictory. Both of the latter are
# the deterministic kernel's business, and a case carrying either must not be
# authored from structure as though it were clean.
_MINIMUM_STRUCTURED_FIELDS = 4


def assess_structured_data(
    *,
    has_diagnosis: bool = False,
    has_body_region: bool = False,
    has_laterality: bool = False,
    medication_count: int = 0,
    allergy_count: int = 0,
    comorbidity_count: int = 0,
    contraindication_count: int = 0,
    has_functional_status: bool = False,
    narrative_words: int = 0,
    unresolved_contradictions: int = 0,
    missing_critical_information: int = 0,
) -> StructuredDataAssessment:
    return StructuredDataAssessment(
        has_diagnosis=has_diagnosis,
        has_body_region=has_body_region,
        has_laterality=has_laterality,
        medication_count=medication_count,
        allergy_count=allergy_count,
        comorbidity_count=comorbidity_count,
        contraindication_count=contraindication_count,
        has_functional_status=has_functional_status,
        narrative_words=narrative_words,
        unresolved_contradictions=unresolved_contradictions,
        missing_critical_information=missing_critical_information,
    )


def needs_extraction(assessment: StructuredDataAssessment) -> tuple[bool, str]:
    """Is the structured patient data insufficient to author from?"""
    if not assessment.has_diagnosis:
        return True, "no structured diagnosis"
    if not assessment.has_body_region:
        return True, "no structured body region"
    if assessment.structured_fields_present < _MINIMUM_STRUCTURED_FIELDS:
        return (
            True,
            f"only {assessment.structured_fields_present} structured fields of "
            f"{_MINIMUM_STRUCTURED_FIELDS} needed",
        )
    if assessment.unresolved_contradictions:
        return True, f"{assessment.unresolved_contradictions} unresolved contradiction(s)"
    if assessment.missing_critical_information:
        return (
            True,
            f"{assessment.missing_critical_information} item(s) of critical information missing",
        )
    if assessment.narrative_words > 0 and assessment.structured_fields_present < 8:
        return True, "a narrative accompanies incomplete structure"
    return False, "structured data is sufficient"


def needs_repair(verdicts: Iterable[dict[str, Any]]) -> tuple[bool, str, list[str]]:
    """Is there anything a single bounded repair could fix?

    Returns (call_repair, reason, repairable_paths).

    A rejection the adjudicator could not say how to fix fails closed. A
    rejection it DID say how to fix - a non-empty repair_instruction, whatever
    the verdict class - is repaired once from the same accepted facts, evidence
    and registry rows, and the repaired claim is re-verified; if it still
    fails, the run holds (there is no second repair). Before this, CONTRADICTED
    / POLICY_VIOLATION / INSUFFICIENT_INFORMATION were unrepairable by class,
    and because a single unrepairable claim cancels the whole repair, one
    instruction-bearing verdict ("change the pain criterion to stop for pain
    that increases during exercise", staging job d997a4cd, 2026-09-06) turned
    ten repairable findings into a hold. That is an architecture failure, not
    clinical uncertainty: the plan still reaches a doctor, and verification is
    not weakened - the repaired value is adjudicated again by the same layer.
    """
    repairable: list[str] = []
    unrepairable: list[str] = []
    for row in verdicts or []:
        verdict = str((row or {}).get("verdict") or "")
        path = str((row or {}).get("claim_path") or "")
        instructed = bool(str((row or {}).get("repair_instruction") or "").strip())
        # A REPAIR CANNOT CREATE SUPPORT. The repair contract forbids any new
        # source, fact, PMID or registry ID, so a refusal whose fix needs
        # support the supplied context does not hold can only be withheld; a
        # repair bought for it returns ABSTAIN or WITHHOLD. Measured on staging
        # (2026-09-29 .. 10-01): 35 of 129 repairs (27 %) delivered nothing,
        # 195 of 599 patches were ABSTAIN/WITHHOLD, $4.01 and 478 s. The
        # verifier now states it per claim (`support_in_context`); a row that
        # predates the field keeps its previous reading.
        if row.get("support_in_context") is False:
            if verdict in UNREPAIRABLE_VERDICTS or verdict in REPAIRABLE_VERDICTS:
                unrepairable.append(path)
            continue
        if verdict in REPAIRABLE_VERDICTS and row.get("repairable") is True:
            repairable.append(path)
        elif (
            verdict in ("CONTRADICTED", "POLICY_VIOLATION")
            and instructed
            and row.get("repairable") is not False
        ):
            # Wrong content the adjudicator knows how to correct from the same
            # context. INSUFFICIENT_INFORMATION stays unrepairable: missing
            # support cannot be repaired from a context that lacks it, so a
            # call would only withhold what the hold already withholds.
            repairable.append(path)
        elif verdict in UNREPAIRABLE_VERDICTS or verdict in REPAIRABLE_VERDICTS:
            unrepairable.append(path)
    # AN UNREPAIRABLE CLAIM IS WITHHELD; IT DOES NOT CANCEL THE REPAIR OF THE
    # OTHERS. This returned "fail closed" the moment ANY claim was unrepairable,
    # so one INSUFFICIENT_INFORMATION verdict threw away the bounded repair that
    # would have fixed the rest — and the run then held with everything
    # withheld. Staging job cd3d6c98 (2026-09-07) is the record: eight claims
    # withheld, the gate reading "1 claim(s) cannot be repaired
    # (['omitted_sections.0']); fail closed", a complete English plan lost. The
    # unrepairable ones are withheld downstream exactly as before; nothing is
    # delivered unverified.
    # One path is one repair question, however many rows refused it (a leaf
    # can carry its own refusal and one promoted from beneath it).
    repairable = list(dict.fromkeys(repairable))
    unrepairable = list(dict.fromkeys(unrepairable))
    if repairable:
        reason = f"{len(repairable)} repairable claim(s)"
        if unrepairable:
            reason += (
                f"; {len(unrepairable)} unrepairable claim(s) withheld ({sorted(unrepairable)[:3]})"
            )
        return True, reason, repairable
    if unrepairable:
        return (
            False,
            f"{len(unrepairable)} claim(s) cannot be repaired ({sorted(unrepairable)[:4]}); withheld",
            [],
        )
    return False, "every claim was supported", []


def route(
    *,
    assessment: StructuredDataAssessment | None = None,
    **_ignored: Any,
) -> RoutingDecision:
    """The three layers, every time.

    The signature keeps `assessment` because callers pass it and because how
    much structure a record already holds is a real input to how much work
    layer 1 has to do — it is recorded in the reasons and used to size the
    budget. It is no longer allowed to remove a layer.

    Repair is never in this list. It is decided only after layer 3 has spoken,
    by `needs_repair`, and it belongs to layer 3.
    """
    reasons: dict[str, str] = {}
    if assessment is not None:
        _, why = needs_extraction(assessment)
        reasons[LLMFunction.ASSESS_PATIENT_CONTEXT.value] = (
            f"layer 1, always: acute risk, data quality and the evidence questions ({why})"
        )
    else:
        reasons[LLMFunction.ASSESS_PATIENT_CONTEXT.value] = "layer 1, always"
    reasons[LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value] = (
        "layer 2, always: the complete candidate, authored once"
    )
    reasons[LLMFunction.VERIFY_COMPLETE_ARTIFACT.value] = (
        "layer 3, always: every consequential claim, and at most "
        f"{MAX_BOUNDED_REPAIRS} bounded repair inside this layer"
    )
    return RoutingDecision(
        functions=(
            LLMFunction.ASSESS_PATIENT_CONTEXT,
            LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN,
            LLMFunction.VERIFY_COMPLETE_ARTIFACT,
        ),
        reasons=reasons,
        logical_stage_count=LOGICAL_LAYERS,
    )
