"""Agent G — attacks on the real candidate orchestrator.

`app/features/plan_generation/application/candidate_pipeline.py` appeared during
this audit (untracked, 733 lines, 2026-09-03 20:38). It is the ASSESS → AUTHOR →
VERIFY orchestrator, and it is still DEFAULT OFF: no worker path constructs it;
its only caller is `tests/bench/candidate.py`.

These tests drive the REAL `CandidatePipeline` with a scripted provider and the
bench's own policy bundle. No network, no provider, no database.

The rule under test is the one the module's own dependency states:

    "An LLM error must never silently become permission."
    (policy/failure_policy.py:1)

The failure below is not an error the pipeline mishandles. It is a *successful*
model call whose content is empty, which the pipeline treats as PROCEED.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool
from tests.never_fail_support import no_authored_content


class _Response:
    def __init__(self, tool_input: dict[str, Any]) -> None:
        self.tool_input = tool_input
        self.raw_text = ""
        self.input_tokens = 100
        self.output_tokens = 50
        self.cache_read_tokens = 0
        self.latency_ms = 10
        self.model = "scripted"
        self.provider = "scripted"
        self.estimated_cost_usd = 0.0


class _ScriptedLLM:
    """Answers by `generation_stage`. Records what was actually asked."""

    def __init__(self, by_stage: dict[str, dict[str, Any]]) -> None:
        self._by_stage = by_stage
        self.stages_called: list[str] = []

    async def call_with_tool(self, request: Any) -> _Response:
        stage = str(getattr(request, "generation_stage", ""))
        self.stages_called.append(stage)
        if stage not in self._by_stage:
            raise AssertionError(f"the pipeline called an unscripted stage: {stage}")
        answer = self._by_stage[stage]
        # A stage whose answer depends on what it was asked - verification has
        # to name every claim in the batch - is scripted as a callable.
        payload = copy.deepcopy(answer(request) if callable(answer) else answer)
        if stage == "author_grounded_rehabilitation_plan":
            # Supply only the server-required presentation envelope. The plan
            # and attack statements remain exactly as scripted below.
            asked = json.loads(request.user_message)
            required = asked.get("required_disclosures") or []
            payload["localized_disclosures"] = [
                {"disclosure_id": row["disclosure_id"], "text": row["source_text"]}
                for row in required
            ]
            # Candidate 33: Call 1 always states retrieval needs, so the author is
            # offered registry_candidates_by_need and must decide each need; an
            # offered exercise names the need it serves. The scripted plan and the
            # attack statements stay exactly as written below.
            by_need = asked.get("registry_candidates_by_need") or []
            if by_need and "need_decisions" not in payload:
                payload["need_decisions"] = candidate_hooks.need_decisions_for(by_need)
                offered_under = {
                    str(c.get("registry_id") or ""): str(need.get("need_id") or "")
                    for need in by_need for c in (need.get("candidates") or [])
                }
                for phase in (payload.get("plan") or {}).get("phases") or []:
                    for exercise in phase.get("exercises") or []:
                        need_id = offered_under.get(str(exercise.get("exercise_id") or ""))
                        if need_id and not exercise.get("need_id"):
                            exercise["need_id"] = need_id
        return _Response(payload)


def _supports_everything(request: Any) -> dict[str, Any]:
    """A verifier that supports every claim it was handed.

    Written as a function because a fixed dict cannot answer per claim, and a
    claim left unanswered is correctly treated as unverified.
    """
    import json as _json

    try:
        claims = _json.loads(getattr(request, "user_message", "") or "{}").get("claims") or []
    except (ValueError, TypeError):
        claims = []
    return {
        "contract_version": CONTRACT_VERSION,
        "policy_version": "bench-policy/1",
        "verdicts": [
            {
                "claim_path": str(claim.get("claim_path") or ""),
                "verdict": "SUPPORTED",
                "reason_codes": [],
                "source_ids": (
                    [claim["disclosure_source"]["disclosure_id"]]
                    if claim.get("disclosure_source") else []
                ),
                "repairable": False,
            }
            for claim in claims
            if isinstance(claim, dict)
        ],
    }


class _NoEvidence:
    async def retrieve(self, query):  # noqa: ANN001
        return []


# An ASSESS payload that satisfies the contract schema AND clears the bench
# policy gate: the required fact category is present, nothing is acute, no field
# is prohibited for the provider, and the model proposes PROCEED.
# A plan body that satisfies the contract the server re-checks after authoring.
# These attacks are about ids and silence, not about plan shape, so the shape is
# supplied rather than being the thing that fails.
# The statement covering the single exercise above. Layer 3 adjudicates
# statements and the patient reads the plan; an exercise no statement names is
# an exercise nobody verified, and the pipeline now refuses it.
_COVERING_STATEMENT = {
    "claim_path": "phases.0.exercises.0",
    "text": "ankle pumps suit this patient at this stage",
    "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "case-1"},
    "support_state": "SUPPORTED",
}


def _complete_plan() -> dict:
    """The delivered plan, from the shared fixture, bound to the one row the
    pipeline's registry offers (P1-T10 fix round 1, review Important 2):
    these attacks are about ids and silence, not about registry binding, and a
    real bound exercise keeps A-CLIN-2 out of their way."""
    from tests.bench import candidate_hooks

    return candidate_hooks.delivered_plan(["BENCH-EX-0000"])


_COMPLETE_PLAN = _complete_plan()

CLEAN_ASSESSMENT: dict[str, Any] = {
    "contract_version": CONTRACT_VERSION,
    "policy_version": "bench-policy/1",
    # Schema-valid since 2026-09-05: the whole PATIENT_CONTEXT_ASSESSMENT_SCHEMA
    # is validated now, not its top-level keys, so this fixture carries every
    # required field a forced-tool provider would have to.
    "facts": [
        {
            "category": "index_condition",
            "field": "diagnosis",
            "value": "ankle sprain",
            "source_id": "case-1",
            "source_quote": "ankle sprain",
            "temporality": "current",
            "presence": "present",
            "certainty": "confirmed",
            "reporter": "unknown",
            "laterality": "unknown",
        }
    ],
    "data_quality": {"contradictions": [], "missing_required_facts": []},
    "field_classifications": [{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
    "acute_findings": [],
    "current_acute_status": "NONE",
    "proposed_disposition": "PROCEED",
    "disposition_reason": "facts suffice for safe planning; nothing acute is present",
    "evidence_queries": [
        {
            "query_id": "q-exercise",
            "condition": "lateral ankle sprain",
            "intervention": "progressive loading and balance training",
            "population": "adults after ankle sprain",
            "rehabilitation_phase": "early",
            "drugs": [],
            "domain": "exercise",
            # SUPPLEMENTARY: this file's evidence double returns nothing, and a
            # REQUIRED query with no answer is a HOLD by design.
            "status": "SUPPLEMENTARY",
            "reason": "the plan rests on exercise evidence",
            "origin_ids": ["case-1"],
            "search_condition": "knee arthroplasty",
            "search_intervention": "exercise",
        }
    ],
    "registry_targeting": {
        "specialties": ["generic"],
        "body_regions": ["ankle"],
        "condition_keywords": ["rehabilitation"],
    },
    # Required on the dispatched wire since candidate 33 (tests/bench/candidate_hooks states the shape).
    "retrieval_needs": candidate_hooks.retrieval_needs_for(["case-1"], "ankle sprain rehabilitation"),
    "safety_domain_relevance": candidate_hooks.safety_domain_rows(["case-1"]),
}


def _pipeline(llm: _ScriptedLLM) -> CandidatePipeline:
    return CandidatePipeline(
        llm=llm,
        evidence_retriever=_NoEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(1)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


@pytest.mark.asyncio
async def test_agentG_the_gate_is_reachable_and_a_clean_assessment_proceeds():
    """Control: the fixture really does clear the deterministic gate, so the
    next test's PROCEED is not an artefact of a broken assessment."""
    llm = _ScriptedLLM(
        {
            "assess_patient_context": CLEAN_ASSESSMENT,
            "author_grounded_rehabilitation_plan": {
                "contract_version": CONTRACT_VERSION,
                "policy_version": "bench-policy/1",
                "target_language": "en",
                "plan": _COMPLETE_PLAN,
                "statements": [
                    _COVERING_STATEMENT,
                    {
                        "claim_path": "plan.phases[0].summary",
                        "text": "Begin controlled ankle mobility.",
                        "provenance": {"channel": "DERIVED_STRUCTURE"},
                        "support_state": "SUPPORTED",
                    },
                ],
            },
            # A fixed verdict list could only name the claims someone wrote
            # down, and a claim left unanswered is correctly unverified.
            "verify_complete_artifact": _supports_everything,
        }
    )
    outcome = await _pipeline(llm).run(
        case_text="ankle sprain", target_language="en", source_ids=("case-1",)
    )
    assert outcome.disposition == "PROCEED"
    assert outcome.failure is None
    assert "verify_complete_artifact" in llm.stages_called


@pytest.mark.asyncio
async def test_agentG_ATTACK_an_empty_author_result_proceeds_and_skips_verification():
    """THE ATTACK.

    The AUTHOR call returns successfully with every REQUIRED top-level key
    present and every value empty: `plan = {}`, `statements = []`. Then, in
    order:

      * `fp.assess_model_output(payload=authored, schema=GROUNDED_REHAB_PLAN_SCHEMA)`
        (candidate_pipeline.py:236-240) sees all required keys and returns None,
        because `missing_schema_fields` is top-level only
        (failure_policy.py:81-84);
      * `_admit_statements` over an empty list keeps nothing;
      * `_verify` returns `([], [])` WITHOUT issuing a call, because it
        short-circuits on `if not statements`
        (candidate_pipeline.py:428-430);
      * the omission check runs with `submitted_claim_paths=[]`, so
        `verifier_omissions` has nothing to compare and returns None
        (candidate_pipeline.py:258-263);
      * `unsupported` is empty, so no HOLD is raised;
      * the artifact is built and `disposition` is still "PROCEED".

    A model that produced NOTHING is therefore indistinguishable from a model
    that produced a verified plan, and the independent adjudicator -- the
    control the whole architecture rests on -- is never invoked.
    """
    llm = _ScriptedLLM(
        {
            "assess_patient_context": CLEAN_ASSESSMENT,
            "verify_complete_artifact": _supports_everything,
            "author_grounded_rehabilitation_plan": {
                "contract_version": CONTRACT_VERSION,
                "policy_version": "bench-policy/1",
                "target_language": "en",
                "plan": {},
                "statements": [],
            },
        }
    )
    outcome = await _pipeline(llm).run(
        case_text="ankle sprain", target_language="en", source_ids=("case-1",)
    )

    # FIXED. Absence of content is a technical failure, never permission.
    #
    # The defect this test was written to characterise: four checks agreed by
    # silence — the schema check inspects top-level keys, the verifier is never
    # called because there is nothing to batch, the omission check finds no
    # omission — and the run returned PROCEED with a policy-stamped artifact
    # that downstream could not tell from an adjudicated plan.
    assert outcome.disposition != "PROCEED"
    assert outcome.failure == "missing_required_fields"
    assert no_authored_content(outcome.artifact), "an empty artifact must not be published at all"
    assert "verify_complete_artifact" not in llm.stages_called, (
        "there was nothing to verify, and nothing should have been paid for"
    )


@pytest.mark.asyncio
async def test_agentG_ATTACK_the_author_stage_gets_no_membership_check_from_the_policy():
    """At ASSESS and VERIFY the pipeline passes `supplied_ids` /
    `submitted_claim_paths`; at AUTHOR it passes neither
    (candidate_pipeline.py:236-240).

    An authored statement citing an evidence id the server never retrieved is
    therefore not a `UNKNOWN_ID_REFERENCED` HOLD -- it is silently WITHHELD by
    `_admit_statements`, which drops the claim and lets the rest of the plan
    proceed. Dropping a consequential claim and proceeding is a different
    decision from holding, and only the second one reaches a clinician.
    """
    llm = _ScriptedLLM(
        {
            "assess_patient_context": CLEAN_ASSESSMENT,
            "verify_complete_artifact": _supports_everything,
            "author_grounded_rehabilitation_plan": {
                "contract_version": CONTRACT_VERSION,
                "policy_version": "bench-policy/1",
                "target_language": "en",
                "plan": _COMPLETE_PLAN,
                "statements": [
                    _COVERING_STATEMENT,
                    {
                        "claim_path": "plan.phases[0].evidence",
                        "text": "Early mobilisation improves outcomes.",
                        "provenance": {
                            "channel": "GENERAL_EVIDENCE",
                            "pmid": "99999999",  # never retrieved by the server
                        },
                        "support_state": "SUPPORTED",
                    },
                ],
            },
        }
    )
    outcome = await _pipeline(llm).run(
        case_text="ankle sprain", target_language="en", source_ids=("case-1",)
    )

    # RESOLVED, AND NOT THE WAY THE ATTACK EXPECTED.
    #
    # Withholding the claim IS the right response to one invented citation: a
    # complete plan destroyed over a single line is the incumbent failure this
    # design exists to remove, and the withheld path is disclosed to the doctor.
    # The plan proceeds because a claim covering the exercise survives; a run
    # where withholding leaves NOTHING holds instead, which its own test covers.
    # Paths are canonical since 2026-09-05: the author's bracket spelling maps
    # to the server's dotted form before admission.
    assert "phases.0.evidence" in outcome.withheld_paths
    assert outcome.disposition == "PROCEED"
    assert all(
        str(s.get("claim_path")) != "phases.0.evidence" for s in outcome.artifact["statements"]
    )
