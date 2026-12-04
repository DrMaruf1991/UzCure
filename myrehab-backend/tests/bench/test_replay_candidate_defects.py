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

STATUS. `candidate_pipeline` now withholds the paths the repair passed over and
HOLDS the run ("silence from the repair is not consent"), and these tests pass
against it. They stay as the regression guard, since the earlier behaviour was
reachable through four checks that all agreed by silence.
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


def _author(_req: LLMRequest, value: Any) -> Any:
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
    from tests.bench.candidate_hooks import delivered_plan

    value["plan"] = delivered_plan([None])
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


# Claims that always pass, so the scenario under test is the repair rather than
# the plan-coverage join: an exercise no verdict supports holds the run earlier,
# which is correct and would mask what this file is about.
_ALWAYS_SUPPORTED = (CLAIMS[0], "phases.0.exercises.0")


def _verify(req: LLMRequest, value: Any) -> Any:
    """One statement passes and the exercise passes; two are rejected."""
    claims = json.loads(req.user_message or "{}").get("claims") or []
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["verdicts"] = [
        {
            "claim_path": str(claim.get("claim_path") or ""),
            "verdict": (
                "SUPPORTED"
                if str(claim.get("claim_path")) in _ALWAYS_SUPPORTED
                or claim.get("disclosure_source")
                else "UNSUPPORTED"
            ),
            "reason_codes": [],
            "source_ids": (
                [claim["disclosure_source"]["disclosure_id"]]
                if claim.get("disclosure_source") else []
            ),
            "repairable": (
                str(claim.get("claim_path")) not in _ALWAYS_SUPPORTED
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

    def __init__(self) -> None:
        self.repaired = False

    def verify(self, req: LLMRequest, value: Any) -> Any:
        return _verify_recheck(req, value) if self.repaired else _verify(req, value)

    def repair(self, req: LLMRequest, value: Any) -> Any:
        self.repaired = True
        return _repair_one_of_two(req, value)


async def _run() -> Any:
    staged = _StagedVerifier()
    provider = SchemaDrivenProvider(
        hooks={
            "assess_patient_context": assess,
            "author_grounded_rehabilitation_plan": _author,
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
    assert staged.repaired, "the regression must reach its partial-repair counterexample"
    return outcome


@pytest.mark.asyncio
async def test_a_rejected_claim_the_repair_ignored_is_not_delivered() -> None:
    """A claim layer 3 rejected and the repair never touched must not be delivered.

    The repair is handed the rejected paths and is under no obligation to patch
    all of them; across the eight real generations the correction round was given
    34-72 paths and returned replacements for 45-55, so a rejected claim it never
    addressed is the ordinary case rather than a pathological one.

    Grep `repair, why, repairable = needs_repair(verdicts)` in
    `candidate_pipeline.py` for the branch this pins; the file is under
    concurrent edit, so the call is the anchor and not a line number.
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
    assert delivered_but_failing == [], (
        f"the artifact delivers {delivered_but_failing} carrying verdict(s) "
        f"{[verdicts[p] for p in delivered_but_failing]}; the repair patched only "
        f"{CLAIMS[1]!r} and {CLAIMS[2]!r} was never re-adjudicated"
    )


@pytest.mark.asyncio
async def test_a_claim_the_repair_passed_over_is_withheld_and_disclosed() -> None:
    """Withholding the claim is not enough; the disposition has to say so.

    A claim layer 3 rejected, which the one repair never addressed, leaves the
    artifact incomplete in a way only the run itself knows about. PROCEED on
    that artifact would tell the doctor screen the plan was fully adjudicated,
    so the run holds and names the reason.
    """
    outcome = await _run()
    kept = {str(s.get("claim_path")) for s in (outcome.artifact or {}).get("statements") or []}
    assert CLAIMS[2] not in kept, f"{CLAIMS[2]} was delivered without being re-adjudicated"
    assert CLAIMS[2] in set(outcome.withheld_paths), (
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
    assert any(
        f.get("kind") == "unrepaired_claims_withheld" for f in outcome.findings
    ), f"the withholding is not disclosed: {outcome.findings}"
