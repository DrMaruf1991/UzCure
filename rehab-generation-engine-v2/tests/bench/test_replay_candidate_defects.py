"""A defect the real-generation replay exposed, pinned without PHI.

WHAT THE REPLAY FOUND. Driving the candidate with the recorded output of eight
real paid generations (`python -m tests.bench.replay <forensic-dir>`) against
`candidate_pipeline.py` at sha256 73e77e48, every one of the seven replayable
jobs delivered claims whose OWN verdict was not SUPPORTED: 4 on `a2a86ea0`, 13
on `76719024`, 68 of 193 on `3181580b`, and `3181580b` returned PROCEED while
doing it. The cause was that the `if repair:` branch re-adjudicated only the
claims the one repair had PATCHED, so a claim layer 3 rejected and the repair
passed over stayed in the artifact — while the `else:` branch beside it withheld
every non-SUPPORTED claim, making the pipeline strictly less safe on the path a
repair took, which is the path 7 of the 8 real generations took.

WHY THESE TESTS USE NO FIXTURE. A finding that depends on the adapter which
projects recorded answers into the candidate's schema is a finding about the
adapter. Everything below runs on `SchemaDrivenProvider`: no recorded data, no
projection, no fixture directory, so the behaviour is the candidate's.

CURRENT CONTRACT. Generation now has exactly Assess, Author and Verify calls.
Rejected claims remain withheld and disclosed; a fourth repair call is forbidden.
The historical repair hook remains a dispatch tripwire. Supported claims stay
available, and neither rejected claim can become supported by silence.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.candidate_hooks import assess
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

# Three claims, each anchored to a supplied fact id so nothing is refused at
# admission and the only thing under test is what layer 3 does with a verdict.
CLAIMS = ("statements.0", "statements.1", "statements.2")


def _author(_req: LLMRequest, value: Any, *, grounded_control=True) -> Any:
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["target_language"] = "en"
    # The author contract requires one localized row per required disclosure
    # (disclosure_localization.disclosure_claims); this replay was recorded
    # before that contract and failed `missing_required_fields` on it, which is
    # not what it tests. Echo the source sentences exactly as the shared bench
    # author does (candidate_hooks.author).
    value["localized_disclosures"] = [
        {"disclosure_id": row["disclosure_id"], "text": row["source_text"]}
        for row in json.loads(_req.user_message or "{}").get("required_disclosures", [])
    ]
    from tests.bench.candidate_hooks import delivered_plan, cite_retrieved

    value["plan"] = delivered_plan([None])
    if grounded_control:
        value["plan"] = cite_retrieved(_req, value["plan"])
    value["statements"] = [
        {
            "claim_path": path,
            "text": f"a consequential clinical sentence, number {index}",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "src-1"},
            "support_state": "SUPPORTED",
        }
        for index, path in enumerate(CLAIMS)
    ]
    # Layer 3 adjudicates statements and the patient reads the plan, so the one
    # exercise above needs a statement at its own path.
    value["statements"].append(
        {
            "claim_path": "phases.0.exercises.0",
            "text": "ankle pumps suit this patient at this stage",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "src-1"},
            "support_state": "SUPPORTED",
        }
    )
    return value


# Only the two adversarial claims are rejected. Required plan fields remain
# supported controls: rejecting them all would test whole-plan invalidation,
# erase the artifact, and never exercise retained-versus-withheld integrity.
_REJECTED = frozenset(CLAIMS[1:])


def _verify(req: LLMRequest, value: Any, *, wide_rejection=False, supported_body_control=False) -> Any:
    """One statement passes and the exercise passes; two are rejected."""
    claims = json.loads(req.user_message or "{}").get("claims") or []
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    def rejected(path):
        if not wide_rejection:
            return path in _REJECTED
        controls = {CLAIMS[0], "phases.0.exercises.0"}
        if supported_body_control:
            controls.add("plan_metadata.diagnosis_short")
        return path not in controls

    value["verdicts"] = [
        {
            "claim_path": str(claim.get("claim_path") or ""),
            "verdict": (
                "SUPPORTED"
                if not rejected(str(claim.get("claim_path")))
                or claim.get("disclosure_source")
                else "UNSUPPORTED"
            ),
            "reason_codes": [],
            "source_ids": (
                [claim["disclosure_source"]["disclosure_id"]]
                if claim.get("disclosure_source") else []
            ),
            "repairable": (
                rejected(str(claim.get("claim_path")))
                and not claim.get("disclosure_source")
            ),
        }
        for claim in claims
    ]
    return value


def _repair_one_of_two(req: LLMRequest, value: Any) -> Any:
    """A repair that fixes ONE of the two rejected claims and ignores the other.

    This is the ordinary case, not a pathological one: across the eight real
    generations the correction round was handed 34-72 rejected paths and
    returned replacements for 45-55 of them, so a rejected claim the repair
    never addressed is what actually happens.
    """
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["patches"] = [
        {
            "claim_path": CLAIMS[1],
            "action": "REPLACE",
            "text": "the same clinical point, rewritten to sit within the record",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "src-1"},
            "preserved_reason_codes": [],
        }
    ]
    return value


def _verify_recheck(req: LLMRequest, value: Any) -> Any:
    claims = json.loads(req.user_message or "{}").get("claims") or []
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["verdicts"] = [
        {
            "claim_path": str(claim.get("claim_path") or ""),
            "verdict": "SUPPORTED",
            "reason_codes": [],
            "source_ids": [],
            "repairable": False,
        }
        for claim in claims
    ]
    return value


class _StagedVerifier:
    """The first verification answers as layer 3; the one after a repair rechecks."""

    def __init__(self, **options) -> None:
        self.options = options
        self.repaired = False

    def verify(self, req: LLMRequest, value: Any) -> Any:
        return _verify_recheck(req, value) if self.repaired else _verify(req, value, **self.options)

    def repair(self, req: LLMRequest, value: Any) -> Any:
        self.repaired = True
        return _repair_one_of_two(req, value)


async def _run(*, wide_rejection=False, supported_body_control=False) -> Any:
    staged = _StagedVerifier(wide_rejection=wide_rejection, supported_body_control=supported_body_control)
    provider = SchemaDrivenProvider(
        hooks={
            "assess_patient_context": assess,
            "author_grounded_rehabilitation_plan": lambda req, value: _author(req, value, grounded_control=not wide_rejection or supported_body_control),
            "verify_complete_artifact": staged.verify,
            "repair_rejected_artifact_paths": staged.repair,
        }
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(8)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = await pipeline.run(
        case_text="a short case that needs a plan",
        target_language="en",
        source_ids=["src-1"],
    )
    assert not staged.repaired, "The three-call contract must never dispatch the historical repair"
    assert [call.stage for call in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ]
    if not wide_rejection:
        assert outcome.failure is None, outcome.findings
        assert outcome.disposition == "PROCEED", outcome.findings
    return outcome


@pytest.mark.asyncio
async def test_rejected_claims_are_not_delivered_without_an_extra_repair_call() -> None:
    """Verify rejects two claims: both disappear, while the supported control stays.

    The historical partial-repair hook is present but must not dispatch.
    No clinical claim can survive solely because an absent repair was silent.
    """
    outcome = await _run()
    artifact = outcome.artifact or {}
    kept = {str(s.get("claim_path")) for s in artifact.get("statements") or []}
    verdicts = {
        str(row.get("claim_path")): str(row.get("verdict"))
        for row in artifact.get("verdicts") or []
    }
    delivered_but_failing = sorted(
        path for path in kept if verdicts.get(path, "SUPPORTED") != "SUPPORTED"
    )
    assert CLAIMS[0] in kept, "The supported control claim must survive"
    assert not ({CLAIMS[1], CLAIMS[2]} & kept)
    assert delivered_but_failing == [], (
        f"the artifact delivers {delivered_but_failing} carrying verdict(s) "
        f"{[verdicts[p] for p in delivered_but_failing]}; the repair patched only "
        f"{CLAIMS[1]!r} and {CLAIMS[2]!r} was never re-adjudicated"
    )


@pytest.mark.asyncio
async def test_both_rejected_claims_are_withheld_and_disclosed_without_repair() -> None:
    """Every withheld rejected claim remains explicitly disclosed to the doctor."""
    outcome = await _run()
    kept = {str(s.get("claim_path")) for s in (outcome.artifact or {}).get("statements") or []}
    assert CLAIMS[2] not in kept, f"{CLAIMS[2]} was delivered without being re-adjudicated"
    assert {CLAIMS[1], CLAIMS[2]} <= set(outcome.withheld_paths), (
        f"{CLAIMS[2]} is neither delivered nor disclosed as withheld: "
        f"{sorted(outcome.withheld_paths)}"
    )
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). The defect this replay was
    # written for is a rejected claim SILENTLY DELIVERED; the two assertions
    # above are that defect and they still stand — it is neither delivered nor
    # undisclosed. Holding the whole run for it was a second defect, measured on
    # staging jobs 69b21fb8, 949ed742 and 4ac2b65d, where three of four
    # languages lost a complete plan over wording the repair could not settle.
    # A rejected claim is withheld and disclosed; what decides the run is the
    # deterministic validation of what remains.
    disclosed = {path for finding in outcome.findings
        if finding.get("kind") == "unverified_claims_withheld"
        for path in finding.get("paths") or []}
    assert set(CLAIMS[1:]) <= disclosed, f"the withholding is not disclosed: {outcome.findings}"


@pytest.mark.asyncio
@pytest.mark.parametrize("supported_body_control", [False, True])
async def test_required_clinical_rejection_saves_a_truthful_incomplete_draft(record_property, supported_body_control):
    """Preserve the original broad rejection and add a supported clinical leaf control."""
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from app.features.plan_generation.application.generation_outcome import generation_outcome
    outcome = await _run(wide_rejection=True, supported_body_control=supported_body_control)
    # One delivery path (R-W7-1): the rejected required texts are withheld on the plan itself, never a second
    # "remainder" artifact.
    assert outcome.artifact.get("delivery") != "DOCTOR_DRAFT"
    result = _outcome_to_result(to_generation_outcome(outcome, "en"))
    typed = generation_outcome("succeeded", result)
    # S2 (79d4fce) persists one vocabulary: a clinical rejection is an incomplete draft, never a technical stop and
    # never "completed": its required texts are the doctor's to write (approval_use_case._blank_required_leaves).
    assert typed == "draft_incomplete"
    assert set(CLAIMS[1:]) <= set(outcome.withheld_paths)
    assert all(not phase.get("goal") for phase in result.get("phases") or [])
    if supported_body_control:
        from tests.bench.candidate_hooks import delivered_plan
        assert result["plan_metadata"]["diagnosis_short"] == delivered_plan([None])["plan_metadata"]["diagnosis_short"]
    record_property("required_rejection_observation", json.dumps({
        "supported_body_control": supported_body_control, "failure": outcome.failure,
        "draft": outcome.artifact.get("draft"), "typed_outcome": typed,
        "verdict": result.get("verdict"), "phase_count": len(result.get("phases") or []),
    }, sort_keys=True))
