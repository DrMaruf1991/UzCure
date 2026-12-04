"""The captured RU verifier conflated plan sequence with cardiac stage codes."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.candidate_pipeline import (
    PLAN_FIELD_SEMANTICS,
    CandidatePipeline,
)
from app.features.plan_generation.application.llm_functions import (
    CONTRACT_VERSION,
    GROUNDED_REHAB_PLAN_SCHEMA,
)
from app.features.plan_generation.application.ports import RegistryExercise
from app.features.plan_generation.domain.entities import Phase
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_candidate_durable_recovery import response


def captured():
    return json.loads(
        (Path(__file__).parents[1] / "fixtures/case4_phase_namespace.json").read_text(
            encoding="utf-8"
        )
    )


def test_actual_author_contract_clarifies_sequence_without_changing_its_values():
    old = captured()["phase_number_schema"]
    new = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["phases"]["items"][
        "properties"
    ]["phase_number"]
    assert "description" not in old
    assert "Programme phase sequence identifier" in new.get("description", "")
    assert "does not establish membership" in new["description"]
    assert {k: v for k, v in new.items() if k != "description"} == old
    assert (
        Phase.model_json_schema()["properties"]["phase_number"]["description"] == new["description"]
    )


def registry(row):
    return RegistryExercise(
        exercise_id=row["registry_id"],
        canonical_name=row["name"],
        display_name_uz=None,
        display_name_ru=None,
        display_name_en=None,
        specialty=row["specialty"],
        body_region=row["body_region"],
        category=None,
        default_sets=None,
        default_reps=None,
        contraindications=row["contraindications"],
        has_verified_video=False,
        video_url=None,
        allowed_phases=list(row["allowed_phases"]),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-Cyrl"])
@pytest.mark.parametrize("bounded_recheck", [False, True])
async def test_new_verifier_context_disambiguates_but_never_promotes_captured_mismatch(
    language, bounded_recheck
):
    f = captured()
    original = deepcopy(f)
    requests = []

    class Provider:
        async def call_with_tool(self, request):
            requests.append(request)
            shared = json.loads(request.user_message)["shared_context"]
            contract = shared.get("phase_namespace_contract")
            assert contract is not None, (
                "Captured request lacks the explicit phase namespace contract"
            )
            assert contract["plan_number_semantics"] == "programme_sequence_identifier"
            assert contract["registry_phase_semantics"] == "registry_native_clinical_stage_labels"
            assert contract["number_to_registry_label_mapping"] is None
            assert contract["mapping_status"] == "not_supplied"
            assert "Unknown clinical applicability remains unknown" in contract["interpretation"]
            assert (
                shared["field_semantics"] == PLAN_FIELD_SEMANTICS == f["captured_field_semantics"]
            )
            assert shared["target_language"] == language
            assert shared["plan"]["phases"][0] == f["phase"]
            assert (
                shared["registry_candidates"][0]["allowed_phases"]
                == f["registry"]["allowed_phases"]
            )
            return replace(
                response(),
                tool_input={
                    "contract_version": CONTRACT_VERSION,
                    "policy_version": "test",
                    "verdicts": [deepcopy(f["verdict"])],
                },
            )

    pipe = CandidatePipeline(
        llm=Provider(),
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    verdicts, calls = await pipe._verify(
        statements=[deepcopy(f["claim"])],
        assessment={},
        pack=[],
        target_language=language,
        signal=CaseSignal(claim_count=1),
        plan={"phases": [deepcopy(f["phase"])]},
        candidates=[registry(f["registry"])],
        bounded_recheck=bounded_recheck,
    )
    assert len(requests) == len(calls) == 1
    assert verdicts == [f["verdict"]]
    assert f == original


@pytest.mark.asyncio
async def test_two_parallel_batches_and_clinics_keep_neutral_contract_but_isolated_context():
    from app.features.plan_generation.application.phase_namespace import phase_namespace_contract

    requests = []

    async def clinic(marker):
        class Provider:
            async def call_with_tool(self, request):
                await asyncio.sleep(0)
                body = json.loads(request.user_message)
                requests.append((marker, body))
                assert body["shared_context"]["accepted_facts"] == [{"fact_id": marker}]
                return replace(
                    response(),
                    tool_input={
                        "contract_version": CONTRACT_VERSION,
                        "policy_version": "test",
                        "verdicts": [
                            {
                                "claim_path": c["claim_path"],
                                "verdict": "SUPPORTED",
                                "reason_codes": [],
                                "source_ids": [],
                                "repairable": False,
                            }
                            for c in body["claims"]
                        ],
                    },
                )

        pipe = CandidatePipeline(
            llm=Provider(),
            evidence_retriever=None,
            exercise_repo=None,
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        )
        claims = [
            {"claim_path": f"reassessment.{i}", "text": f"{marker}:{i}"}
            for i in range(170)
        ]
        return await pipe._verify(
            statements=claims,
            assessment={"facts": [{"fact_id": marker}]},
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=170),
        )

    results = await asyncio.gather(clinic("clinic-a"), clinic("clinic-b"))
    assert len(requests) == 4
    assert all(len(rows) == 170 and len(calls) == 2 for rows, calls in results)
    assert all(
        body["shared_context"]["phase_namespace_contract"] == phase_namespace_contract()
        for _, body in requests
    )
    for marker in ("clinic-a", "clinic-b"):
        bodies = [body for owner, body in requests if owner == marker]
        assert bodies[0]["shared_context"] == bodies[1]["shared_context"]
    mutated = phase_namespace_contract()
    mutated["number_to_registry_label_mapping"] = {"1": "phase_2_early"}
    assert phase_namespace_contract()["number_to_registry_label_mapping"] is None
