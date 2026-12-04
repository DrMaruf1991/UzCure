"""LLM calls receive what they need, not what happens to be at hand (owner rule 2026-09-29).

Measured on staging (Fable audit, 20 jobs on d378a64e):
- the evidence pack reached the author uncapped: 2-49 full abstracts, up to
  124k chars (56% of the author input), 9.3% of them cited; the cap that
  existed (top 12, one per question kept) was never called;
- a repair of any `phases.` path re-sent the whole 40-row registry pool
  (43-48k chars, 41-49% of the repair input), although only a rejected
  EXERCISE can need a replacement.
"""

from types import SimpleNamespace

from app.features.plan_generation.application import candidate_pipeline as cp
from tests.pipeline_source import pipeline_source

SOURCE = pipeline_source()


def test_the_evidence_pack_is_capped_with_per_question_coverage():
    """Literature is capped by relevance rank; the patient's own medicine labels
    are a separate channel the cap never chooses among (behaviour, including the
    literature cap of 12, is pinned in test_patient_medicine_labels_reach_the_pack)."""
    retrieve = SOURCE[SOURCE.index("async def _retrieve(") : SOURCE.index("async def _registry_candidates(")]
    assert "select_by_relevance_rank(" in retrieve
    assert "is_label_evidence_id" in retrieve
    assert "return [article for article in pack if article.pmid in kept]" in retrieve


def test_only_an_exercise_path_needs_replacement_candidates():
    assert cp._EXERCISE_PATH.match("phases.0.exercises.3")
    assert cp._EXERCISE_PATH.match("phases.1.exercises.0.sets")
    for path in ("phases.0.regression_criteria", "phases.0.duration", "safety_alerts.0", "phases.0.goal"):
        assert not cp._EXERCISE_PATH.match(path)


def _item(eid, region):
    return SimpleNamespace(exercise_id=eid, body_region=region)


def test_repair_alternates_are_few_and_same_region():
    pipeline = cp.CandidatePipeline.__new__(cp.CandidatePipeline)
    pipeline._candidate_row = lambda item, lang: {"registry_id": item.exercise_id}
    pool = [_item("USED_KNEE", "KNEE")] + [_item(f"KNEE_{i}", "KNEE") for i in range(9)] + [_item("HIP_1", "HIP")]
    alternates = pipeline._repair_alternates(pool, [{"registry_id": "USED_KNEE"}], "en")
    ids = [row["registry_id"] for row in alternates]
    assert len(ids) == cp._REPAIR_ALTERNATES and all(i.startswith("KNEE_") for i in ids)


def test_repair_and_recheck_calls_state_their_paths():
    assert cp._paths_reason("rejected path", ["b", "a", "a"]) == "2 rejected paths: a, b"
    repair = SOURCE[SOURCE.index("async def _repair(") :]
    assert 'call_reason=_paths_reason("rejected path", wanted)' in repair
