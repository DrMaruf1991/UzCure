"""The verifier is sent what the artifact rests on, not the whole shelf.

Production job 43a8992943af431aa0a224a4ff547d4a (2026-09-06) spent 161.2 s and
82,589 input tokens verifying a two-phase plan, and 36,136 more on a bounded
repair that emitted 423 tokens. The shared context carried all 29 retrieved
passages and all 40 registry candidates on every one of those calls, while the
plan cited a handful and used six exercises. A passage nobody cited cannot
support a claim and a registry row nobody used cannot contradict a dose, so
neither can change a verdict.

These tests hold the trim in place and hold its limits: an artifact that cites
nothing is judged against no passage (A-CALL-4 removed the whole-pack
fallback), and a claim citing a source that is not in the pack still fails.
"""

from __future__ import annotations

from app.features.plan_generation.application import candidate_pipeline as cp
from tests.pipeline_source import pipeline_source


def _Article(pmid: str, title: str):
    """Use the production contract so new metadata cannot drift in the fixture."""
    from app.features.plan_generation.application.ports import EvidenceArticle

    return EvidenceArticle(
        pmid=pmid, title=title, journal="Test", year="2024",
        passage="passage " + pmid, query_ids=("q1",), domain="rehabilitation",
        source="pubmed", url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", is_rct=True,
    )


def _exercise(registry_id: str, name: str):
    """A registry row built from the real dataclass, so the fixture cannot
    drift from the shape the pipeline reads."""
    from dataclasses import fields as dataclass_fields

    from app.features.plan_generation.application.ports import RegistryExercise

    values: dict[str, object] = {}
    for f in dataclass_fields(RegistryExercise):
        annotation = str(f.type)
        if "list" in annotation:
            values[f.name] = []
        elif "dict" in annotation or "Mapping" in annotation:
            values[f.name] = {}
        elif "int" in annotation:
            values[f.name] = 0
        elif "float" in annotation:
            values[f.name] = 0.0
        elif "bool" in annotation:
            values[f.name] = False
        else:
            values[f.name] = ""
    values["exercise_id"] = registry_id
    values["canonical_name"] = name
    return RegistryExercise(**values)


def _pipeline() -> cp.CandidatePipeline:
    return cp.CandidatePipeline.__new__(cp.CandidatePipeline)


PACK = [_Article("31234567", "Quadriceps setting after TKA"), _Article("28123456", "Gait retraining"), _Article("29999999", "Unrelated")]
CANDIDATES = [_exercise("TKA_QUAD_SET_001", "Quadriceps setting"), _exercise("TKA_SIT_TO_STAND_001", "Sit to stand"), _exercise("SHOULDER_PENDULUM_001", "Pendulum")]
PLAN = {
    "phases": [
        {
            "phase_name": "Protected motion",
            "exercises": [
                {"name": "Quadriceps setting", "registry_id": "TKA_QUAD_SET_001", "claim_provenance": [{"pmid": "31234567"}]},
            ],
        }
    ],
    "safety_alerts": [{"alert": "Stop on chest pain", "source": "policy:exercise-session-termination"}],
}


def test_only_the_cited_passages_and_the_safety_reference_travel():
    pipeline = _pipeline()
    cited = pipeline._cited_identifiers(PLAN, [])
    rows, withheld = pipeline._verifier_evidence(PACK, cited)
    identifiers = {str(row.get("pmid") or row.get("id")) for row in rows}
    assert "31234567" in identifiers, "the passage the plan cites is sent"
    assert "29999999" not in identifiers, "a passage nobody cited is not sent"
    assert withheld == 2


def test_an_artifact_that_cites_nothing_is_judged_against_no_passage():
    pipeline = _pipeline()
    rows, withheld = pipeline._verifier_evidence(PACK, set())
    assert rows == []
    assert withheld == len(PACK)


def test_a_claim_citing_a_source_outside_the_pack_is_still_unsupportable():
    """The trim removes passages nobody cited; it can never add one.

    A claim citing 99999999 could not be supported before the trim (the pack
    does not hold it) and cannot be supported after it, which is the property
    that makes the trim safe.
    """
    pipeline = _pipeline()
    cited = pipeline._cited_identifiers({"claim": "cites 99999999"}, [])
    rows, _ = pipeline._verifier_evidence(PACK, cited)
    identifiers = {str(row.get("pmid") or row.get("id")) for row in rows}
    assert "99999999" not in identifiers


def test_only_the_registry_rows_the_plan_used_travel():
    pipeline = _pipeline()
    rows, withheld = pipeline._verifier_candidates(CANDIDATES, PLAN)
    names = {str(row.get("name") or "").lower() for row in rows}
    assert "quadriceps setting" in names
    assert "pendulum" not in names
    assert withheld == 2


def test_a_plan_that_uses_no_registry_row_sends_no_registry_row():
    """RG-7: staging 84b2265e used 0 of 40 offered rows and the whole pool went
    to the verifier (42.7k input tokens, +11.3k). A plan with no registry row
    has no canonical entry to compare; duplicates of offered rows are decided
    by the server before verification (registry_gap_review)."""
    pipeline = _pipeline()
    rows, withheld = pipeline._verifier_candidates(CANDIDATES, {"phases": [{"exercises": [{"name": "Something invented"}]}]})
    assert rows == []
    assert withheld == len(CANDIDATES)


def test_the_run_states_what_it_withheld():
    source = pipeline_source()
    assert '"evidence_withheld_uncited"' in source
    assert '"registry_withheld_unused"' in source
    runner = open(cp.__file__.replace("candidate_pipeline", "candidate_runner"), encoding="utf-8").read()
    assert '"context_trim"' in runner, "the persisted metadata states the trim"


def test_the_trim_and_the_routing_are_read_after_the_layers_ran():
    """Both were assigned early in `run` and were empty on every job: the
    routing had no calls to summarise yet and the trim had not been computed
    (staging job f106c321, 2026-09-06). They are read where the artifact is
    assembled, which is after all three layers."""
    source = pipeline_source()
    trim = source.index("outcome.context_trim = dict(")
    routing = source.index("outcome.routing_meta = routing")
    artifact = source.index("outcome.artifact = {")
    verify = source.index("async def _verify(")
    assert trim < artifact and routing < artifact, "assigned before the artifact is built"
    run = source.split("async def run(")[1]
    assert run.index("await self._verify(") < run.index("outcome.context_trim = dict("), (
        "the trim is read before layer 3 has set it"
    )
    assert verify > 0
