"""The run's timeline books the presentations once, by their wall clock.

Preview 2026-10-07: segment_seconds summed the latencies of parallel
translation calls, so job 72adab71 reported 247 s of translation inside a
223 s job - a timeline nobody could read as time. Under the three-call contract
(owner, 2026-10-09) a generation sends no presentation request: VERIFY judges
every language inside its one call, booked once by its own wall clock, and the
four presentations are derived afterwards in a "presentations" segment that
holds no request time. The segments still never add up to more than the run.

DETERMINISTIC CLOCK (2026-10-11). The verify call used to `asyncio.sleep(0.3)`
and the test read the real monotonic clock: on Windows the loop may wake a
sleeper up to one timer tick early, and the full suite once measured 0.297 s for
a 0.3 s sleep (`assert 0.3 <= 0.297`, outputs/pytest-fix4.log) while it passed
3/3 alone. The bounds are the claim, not the host's timer: the modules that book
segments read a virtual clock that advances only when a call completes, and a
call that overlaps another moves it to `start + CALL_SECONDS` (wall time, never
a sum), so "booked once" is still `CALL_SECONDS <= verify < 2 * CALL_SECONDS`.
"""
import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application import candidate_pipeline as pipeline_module
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.pipeline import verification as verification_module
from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.pipeline.outcome import attribute_aborted_seconds
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE
from tests._clock import patch_module_clock

CALL_SECONDS = 0.3


class _WallClock:
    """Monotonic time that moves only when a simulated call completes.

    Starts at the real clock so deadlines computed elsewhere stay consistent.
    A call that started at `t` ends at `max(now, t + CALL_SECONDS)`: concurrent
    calls overlap exactly as wall time does, sequential calls add up.
    """

    def __init__(self):
        import time

        self.now = time.monotonic()

    def monotonic(self):
        return self.now

    async def call(self, seconds):
        started = self.now
        await asyncio.sleep(0)
        self.now = max(self.now, started + seconds)


@pytest.mark.asyncio
async def test_the_multilingual_verdict_is_booked_once_and_the_derivation_holds_no_request_time(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    clock = _WallClock()
    for module in (pipeline_module, verification_module):
        patch_module_clock(monkeypatch, module, clock.monotonic)
    stages = []

    class Provider(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            stages.append(req.generation_stage)
            response = await super().call_with_tool(req)
            if req.generation_stage == "verify_complete_artifact":
                await clock.call(CALL_SECONDS)
                response = replace(response, latency_ms=int(CALL_SECONDS * 1000))
            return response

    repo = BenchExerciseRepo()
    repo.pool = [replace(row, registry_content_sha256="a" * 64) for row in repo.pool]
    pipe = CandidatePipeline(llm=Provider(hooks=candidate_hooks.HOOKS), evidence_retriever=BenchEvidence(),
                             exercise_repo=repo, policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
                             provider_name="bench")
    outcome = await asyncio.wait_for(pipe.run(case_text=CASE, target_language="ru", source_ids=["case_history"],
                                              presentation_contract_version=p.MASTER_CONTRACT), timeout=120)
    assert outcome.artifact["plan_presentations"]["presentations"]["ru"]["state"] == "READY"
    assert not {p.TRANSLATE_STAGE, p.VERIFY_STAGE} & set(stages)
    segments = outcome.segment_seconds
    # The one verdict over every language: one call's wall clock, booked once.
    assert CALL_SECONDS <= segments["llm:verify_complete_artifact"] < CALL_SECONDS * 2
    # Derivation is bookkeeping, not a request.
    assert 0 <= segments["presentations"] < CALL_SECONDS
    assert not any(key.endswith(p.TRANSLATE_STAGE) or key.endswith(p.VERIFY_STAGE) for key in segments)
    assert sum(value for key, value in segments.items() if key != "unattributed") <= outcome.wall_seconds + 0.05


def test_an_aborted_presentation_call_is_inside_the_presentations_wall_clock():
    segments = {"presentations": 30.0, "llm:assess_patient_context": 20.0}
    aborted = [{"stage": p.TRANSLATE_STAGE, "latency_ms": 12000}, {"stage": p.VERIFY_STAGE, "latency_ms": 4000},
               {"stage": "assess_patient_context", "latency_ms": 5000}]
    out = attribute_aborted_seconds(segments, aborted, 60.0)
    assert f"llm:aborted:{p.TRANSLATE_STAGE}" not in out and f"llm:aborted:{p.VERIFY_STAGE}" not in out
    assert out["llm:aborted:assess_patient_context"] == 5.0
