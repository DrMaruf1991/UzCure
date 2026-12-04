"""The sex and pregnancy status the doctor submitted reach Call 1 (ledger A02-F1).

`GeneratePlanRequestDTO.patient_gender` / `is_pregnant` were validated, stored on
the job payload and then dropped: the worker built Call 1's case text and its
citable sources from the narrative and the record snapshot only. Driven through
the real worker (real job table, real command validation, the real case/source
builders) into the real three-call pipeline on the offline bench; the Call 1
request is captured as the provider receives it. No provider is contacted.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    real_db,
    seed_job,
)


class _Captured(Exception):
    pass


@pytest.mark.parametrize(
    "gender, pregnant, expected",
    [("female", True, ("female", "true")), ("male", False, ("male", "false"))],
)
async def test_the_submitted_fields_are_in_the_call_1_request(
    real_db, monkeypatch, gender, pregnant, expected
):
    from types import SimpleNamespace

    from app.features.plan_generation.application import candidate_runner
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    seen: dict = {}

    class CapturingProvider:
        def __init__(self):
            self.inner = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))

        async def call_with_tool(self, req):
            if req.generation_stage == "assess_patient_context":
                seen["user_message"] = req.user_message
                raise _Captured()
            return await self.inner.call_with_tool(req)

    async def real_pipeline(**kw):
        seen["source_ids"] = list(kw["source_ids"])
        pipeline = CandidatePipeline(
            llm=CapturingProvider(),
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )
        return await pipeline.run(
            case_text=kw["case_text"],
            target_language=kw["target_language"],
            source_ids=kw["source_ids"],
            source_texts=kw["source_texts"],
            report_progress=kw["report_progress"],
        )

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", real_pipeline)
    monkeypatch.setattr(
        worker, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )
    monkeypatch.setattr(worker, "build_llm_provider", lambda: object())
    seed_job(real_db.factory, "submitted")
    payload = {**PAYLOAD, "patient_gender": gender, "is_pregnant": pregnant}
    await worker._run_job(job_id="submitted", payload=payload)

    message = seen.get("user_message") or ""
    assert message, "Call 1 was never issued"
    assert "submitted_fields" in seen["source_ids"], "the submitted fields are not a source"
    assert f"patient_gender: {expected[0]}" in message, "the submitted sex never reached Call 1"
    assert f"is_pregnant: {expected[1]}" in message, "the pregnancy status never reached Call 1"


async def test_nothing_is_invented_when_nothing_was_submitted(real_db, monkeypatch):
    from app.domain import plan  # noqa: F401  (import side effects match the worker)
    from app.features.plan_generation.domain import GeneratePlanCommand

    cmd = GeneratePlanCommand.model_validate(dict(PAYLOAD))
    assert "submitted_fields" not in worker._candidate_source_texts(cmd)
    assert "submitted_fields" not in worker._candidate_case_text(cmd)
