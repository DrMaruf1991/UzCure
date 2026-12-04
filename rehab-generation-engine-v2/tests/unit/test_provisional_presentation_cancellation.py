"""Clinical failure/cancellation cannot purchase optional presentation work."""
import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["clinical_failure", "caller_cancel"])
async def test_pipeline_buys_no_presentations_on_unsuccessful_clinical_exit(monkeypatch, mode):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    started = asyncio.Event()
    seen = []

    class Provider(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            seen.append(req.generation_stage)
            if req.generation_stage == p.TRANSLATE_STAGE:
                raise AssertionError("Optional dispatch preceded clinical finalization")
            if req.generation_stage == "verify_complete_artifact":
                started.set()
                if mode == "clinical_failure":
                    raise RuntimeError("synthetic clinical transport failure")
                await asyncio.Event().wait()
            if req.generation_stage == p.VERIFY_STAGE:
                raise AssertionError("Language verification escaped its clinical prerequisite")
            return await super().call_with_tool(req)

    repo = BenchExerciseRepo()
    repo.pool = [replace(row, registry_content_sha256="a" * 64) for row in repo.pool]
    pipe = CandidatePipeline(llm=Provider(hooks=candidate_hooks.HOOKS),
        evidence_retriever=BenchEvidence(), exercise_repo=repo,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    task = asyncio.create_task(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"],
                                       presentation_contract_version=p.MASTER_CONTRACT))
    await started.wait()
    if mode == "caller_cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        result = await task
        if result.artifact:
            views = result.artifact["plan_presentations"]["presentations"]
            # Nothing was bought for a failed clinical run (`seen` below). A doctor
            # draft's locales are its typed cause's reviewed copy (no dispatch,
            # plan_presentations.typed_presentations); no other row may be READY.
            assert all(views[lang]["state"] != "READY" or views[lang]["reason"] == p.TYPED_COPY_REASON
                       for lang in p.LANGUAGES[1:])
    assert p.TRANSLATE_STAGE not in seen and p.VERIFY_STAGE not in seen
    assert not any(child.get_name() == "plan-deferred-presentations" and not child.done()
                   for child in asyncio.all_tasks())
