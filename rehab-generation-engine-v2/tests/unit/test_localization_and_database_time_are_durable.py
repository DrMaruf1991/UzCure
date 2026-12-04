"""S1: localization and database time are measured where they happen and persisted.

LIVE preview (2026-10-08, read-only): localization had no stage of its own. Its
calls ran inside the `bind_demonstrations` boundary (job 984839ae: the boundary's
28.9 s was entirely presentation calls), and only a total wall time reached the
result, so a slow locale could not be named. Per-job pool acquisition and query
time were measured (core/database_metrics) but only logged.

Under the three-call contract (owner, 2026-10-09) a generation has no per-locale
work left to time: AUTHOR writes every language and VERIFY judges every language
inside their own calls, each timed as its own segment, and the four
presentations are derived from those answers in a measured "presentations"
segment. Invariant: the persisted safety block names that derivation's time and
the two calls that carry the localization, no per-locale request ran
(localization_timeline is empty), each presented locale's outcome (state and
reason) is persisted with the plan, and the database acquisition (pool wait
included) and query time this run spent so far are persisted.
"""
import asyncio

from app.core.database_metrics import DatabaseMetrics, metrics_scope
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome


def test_each_presented_locale_states_its_own_outcome_and_the_derivation_is_timed():
    from app.features.plan_generation.application import plan_presentations as p
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(SchemaDrivenProvider(hooks=candidate_hooks.HOOKS), sleep=no_sleep),
                             evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipe.run(case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
                                   target_language="uz", source_ids=["case_history"],
                                   presentation_contract_version=p.MASTER_CONTRACT))
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    meta = candidate_safety_meta(outcome)
    assert not {p.TRANSLATE_STAGE, p.VERIFY_STAGE} & {call.operation for call in outcome.calls}
    assert meta["localization_timeline"] == []
    segments = meta["segment_seconds"]
    assert isinstance(segments["presentations"], float) and segments["presentations"] >= 0
    assert {"llm:author_grounded_rehabilitation_plan", "llm:verify_complete_artifact"} <= set(segments)
    views = outcome.artifact["plan_presentations"]
    for lang in p.LANGUAGES:
        row = views["presentations"][lang]
        assert row["state"] == "READY" and row["reason"], row
    assert views["displayed_language"] == "uz"


def test_the_persisted_safety_block_carries_the_localization_timeline_and_database_time():
    from app.features.plan_generation.application.candidate_runner import candidate_safety_meta

    outcome = CandidateOutcome(disposition="SUCCEEDED", artifact=None)
    outcome.localization_timeline = [{"locale": "ru", "state": "READY", "chunks": 2,
                                      "started_s": 0.0, "ended_s": 1.5, "seconds": 1.5,
                                      "started_at": "2026-10-08T00:00:00+00:00"}]
    metrics = DatabaseMetrics()
    metrics.acquisition_finished(0.25, False)
    metrics.query_finished(0.5, False)
    with metrics_scope(metrics):
        meta = candidate_safety_meta(outcome)
    assert meta["localization_timeline"] == outcome.localization_timeline
    assert meta["database_metrics"]["acquisition_count"] == 1
    assert meta["database_metrics"]["acquisition_max_seconds"] == 0.25
    assert meta["database_metrics"]["query_seconds"] == 0.5


def test_outside_a_measured_run_database_time_is_absent_not_zero():
    from app.features.plan_generation.application.candidate_runner import candidate_safety_meta

    meta = candidate_safety_meta(CandidateOutcome(disposition="SUCCEEDED", artifact=None))
    assert meta["database_metrics"] is None
