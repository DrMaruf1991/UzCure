"""What is signed is what is delivered.

The artifact is signed at the end of the run and an approval binds to that
signature, so a plan edited after approval cannot be delivered as the approved
one. That guarantee is only as good as the rule that nothing touches the
artifact after the signature is taken.

On 2026-09-07 a timing field — `segment_seconds`, pure observability — was
written into the artifact one line AFTER the signature. Every later
recomputation then disagreed with the stored value and the delivery guard
refused sound plans: fifteen unit tests failed at once, among them
`test_an_approved_artifact_is_deliverable` and
`test_refuteD_B3_may_deliver_recomputes_the_signature`. The defect was not the
field; it was that a well-meaning addition COULD land there at all.

Two tests hold the rule: the signature a finished run carries still matches its
own artifact, and no assignment to the artifact appears after the signing line.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    artifact_signature,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = "58-year-old man, nine days after right total knee arthroplasty, walking 60 metres."


def _run():
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def test_the_signature_a_finished_run_carries_matches_its_own_artifact():
    outcome = _run()
    assert outcome.disposition == "PROCEED", outcome.findings
    stored = outcome.artifact["artifact_signature"]
    body = {k: v for k, v in outcome.artifact.items() if k != "artifact_signature"}
    assert artifact_signature(body) == stored


def test_the_timing_record_travels_beside_the_artifact_not_inside_it():
    outcome = _run()
    assert outcome.segment_seconds, "the run must still state where its time went"
    assert "segment_seconds" not in outcome.artifact


def test_no_line_writes_to_the_artifact_after_it_is_signed():
    """The barrier. A future addition after the signing line reinstates the
    defect this file exists to prevent, so the shape is held here rather than
    trusted to review."""
    source = Path(
        "app/features/plan_generation/application/candidate_pipeline.py"
    ).read_text(encoding="utf-8")
    marker = 'outcome.artifact["artifact_signature"] = artifact_signature(outcome.artifact)'
    assert source.count(marker) == 1
    after = source[source.index(marker) + len(marker) :]
    assert "outcome.artifact[" not in after, "something is written to the artifact after signing"
    assert "outcome.artifact.update" not in after
