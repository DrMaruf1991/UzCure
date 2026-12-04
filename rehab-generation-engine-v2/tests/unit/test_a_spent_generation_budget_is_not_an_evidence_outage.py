"""A generation whose deadline leaves no evidence window never claims the evidence source was unreachable.

W5 measured it on the release gate: a resumed job with 13 s of budget left failed
EVIDENCE_SOURCE_UNREACHABLE without attempting a search. evidence_time_budget() returns 0 when the remaining
generation time cannot fund the author and verifier calls; a 0-second timer then expired and the job blamed
the source. The truthful answer is GENERATION_DEADLINE_REACHED: no source was contacted.
"""
import asyncio
import time

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.candidate_hooks import HOOKS
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = " ".join(["The clinician requests a rehabilitation plan for this person."] * 5)


def _run(deadline_from_now: float | None):
    evidence = BenchEvidence()
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(HOOKS), word="alfa"),
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
        generation_deadline_monotonic=None if deadline_from_now is None else time.monotonic() + deadline_from_now,
    )
    return asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"])), evidence


def test_no_evidence_window_is_a_generation_deadline_not_a_source_outage():
    # 20 s: Call 1 is fundable (>= 10 s after the 5 s reserve); author + verifier + finalization (25 s) are not.
    outcome, evidence = _run(20.0)
    assert evidence.retrievals == [], "no source may be contacted when no window remains"
    assert outcome.failure != fp.FailureKind.EVIDENCE_SOURCE_UNREACHABLE.value, outcome.failure
    assert (outcome.technical_failure or {}).get("code") == "GENERATION_DEADLINE_REACHED", outcome.technical_failure


def test_control_an_unbounded_run_still_retrieves():
    outcome, evidence = _run(None)
    assert evidence.retrievals, (outcome.disposition, outcome.failure)
