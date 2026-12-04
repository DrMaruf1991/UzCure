"""The three-layer artifact names its patient, and the plan row reads as an object.

This runs the REAL pipeline — three layers, offline, against the bench's
schema-driven provider double, no network and no money — and checks what the
delivery chain relies on: the artifact is bound to the patient it was written
for, and `ai_raw_response` is read as an object whatever the driver returns.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.candidate_hooks import HOOKS
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider


def _run_candidate():
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(HOOKS), word="alfa"),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(
            case_text="Patient with diagnosis knee osteoarthritis on ibuprofen. " * 20,
            target_language="en",
            source_ids=["src-1", "src-2", "src-3"],
            subject={"patient_id": 77, "clinic_id": 3},
        )
    )


@pytest.fixture(scope="module")
def outcome():
    result = _run_candidate()
    assert result.disposition == "PROCEED", result.failure
    return result


def test_the_artifact_the_doctor_reads_names_the_patient_it_was_written_for(outcome):
    """`subject` is what stops an approval being carried between patients.

    It is on the artifact and IS covered by the artifact signature — and it is
    NOT among the fields `candidate_safety_meta` carries into the job result, so
    it does not survive persistence. The delivery gate therefore binds the
    approval to the patient the SERVER resolved from the job instead; this test
    pins the gap rather than the workaround.
    """
    from app.features.plan_generation.application.candidate_runner import (
        candidate_safety_meta,
    )

    assert outcome.artifact["subject"] == {"patient_id": 77, "clinic_id": 3}
    assert "subject" not in candidate_safety_meta(outcome)


def test_a_json_string_ai_raw_reads_as_the_same_object():
    """`ai_raw_response` is a JSON column read through raw SQL. psycopg2
    deserializes it; a driver that does not hands back the string, and one
    coercion serves every reader in `_mark_delivered_sync`."""
    from app.features.plan_generation.infrastructure.plan_writer import _as_json_object

    as_text = json.dumps({"phases": [{"phase_number": 1}]})
    assert _as_json_object(as_text)["phases"][0]["phase_number"] == 1
    # Anything that is not an object at all is empty, never a crash mid-delivery.
    assert _as_json_object(None) == {}
    assert _as_json_object("not json") == {}
    assert _as_json_object("[1, 2]") == {}
