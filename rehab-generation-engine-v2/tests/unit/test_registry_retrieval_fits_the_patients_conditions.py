"""ROOT REG-1: per-need registry retrieval offered rows for OTHER patients' conditions.

Staging (engine 61743d5, jobs 8b29f360 TKA, 092c21f0 hip, bdd24020 stroke, 100cedf4 ARDS):
`sources._registry_candidates` passed Call 2 only the need query and the plan
language; `RetrievalEligibility` admitted a row on language and exclusions
alone, so the TKA "stairs" need was offered the stroke and cardiac rows
NEURO_BRAIN_GAIT_STAIR_001, CR_AEROBIC_STAIRS_001 and CR_EXT_STAIR_NEG_001
while KNEE_TKA_STAIR_TRAIN_001 (applies to tka_rehab) and
GER_FALL_STAIR_TRAIN_001 (fall_risk, stair_difficulty) - rows the registry
records for THIS patient's conditions - were never offered.

Invariant: Call 1's registry condition keys reach eligibility; rows whose
recorded applicability includes one of them come first, rows that record
none follow, and a row recorded only for other conditions is offered only as
a disclosed fallback (named per candidate and in the audit). The registry's
own `applicable_conditions` is the only clinical source read; no condition
list, synonym or rule lives in code.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.infrastructure.registry_retrieval import (
    RegistryRetrievalService,
    RetrievalEligibility,
    retrieve_registry_by_need,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    RegistrySearchRow,
    StaticRegistryRowSource,
    content_sha256,
)

# The TKA case's Call 1 condition keys, exactly as recorded (job 8b29f360).
TKA_CONDITIONS = ["total_knee_arthroplasty", "tka_rehab", "knee_stiffness", "quad_weakness",
                  "fall_risk", "stair_difficulty"]

# Recorded applicability of the rows (data/registry-import clinical metadata).
ROWS = {
    "NEURO_BRAIN_GAIT_STAIR_001": ("Stair training after brain injury", ("stroke_ischemic", "tbi")),
    "CR_AEROBIC_STAIRS_001": ("Stair climbing aerobic", ("post_cabg", "stable_angina")),
    "CR_EXT_STAIR_NEG_001": ("Stair negotiation cardiac", ("heart_failure_hfref", "post_pci")),
    "PULMV3_022": ("Stair climbing with breathing control", ()),
    "ASSIORTH_014": ("Stairs with crutches", ()),
    "KNEE_TKA_STAIR_TRAIN_001": ("Stair training after knee replacement", ("tka_rehab", "total_knee_replacement")),
    "GER_FALL_STAIR_TRAIN_001": ("Stair training for fall prevention", ("fall_risk", "stair_difficulty")),
}
# The recorded staging cosine order for the TKA stairs need; the two rows that
# apply to this patient rank 6th and 7th, below the five that were offered.
RECORDED_ORDER = list(ROWS)


def _rows() -> list[RegistrySearchRow]:
    return [
        RegistrySearchRow(
            exercise_id=i, canonical_name=name, names={"en": name},
            instruction_en="Synthetic reviewed instruction.", instruction_languages=frozenset({"en"}),
            applicable_conditions=conditions,
        )
        for i, (name, conditions) in ROWS.items()
    ]


class _Vectors:
    """A pgvector-like store: ranks `order` restricted to the ids it is asked about, to `depth`."""

    def __init__(self, order: list[str]):
        self.order = order
        self.calls: list[list[str]] = []

    def coverage(self, *, model, version, expected):
        return {"current": len(expected), "stale": 0, "missing": 0}

    def rank(self, *, model, version, expected, query_vectors, depth):
        self.calls.append(sorted(expected))
        ranked = [(i, 1.0 - n / 100) for n, i in enumerate(self.order) if i in expected][:depth]
        return [list(ranked) for _ in query_vectors], {"current": len(expected), "stale": 0, "missing": 0}


class _Embedder:
    model = "test-embedding"

    async def embed(self, texts, *, purpose):
        return [[1.0, 0.0] for _ in texts]


async def _run_sync(fn):
    return fn()


def _service(order=RECORDED_ORDER, top_k=5):
    vectors = _Vectors(order)
    return RegistryRetrievalService(
        rows=StaticRegistryRowSource(_rows()), vectors=vectors, embedder=_Embedder(),
        top_k=top_k, run_sync=_run_sync,
    ), vectors


def _offer(conditions, order=RECORDED_ORDER, query="zz semantic need"):
    service, vectors = _service(order)

    async def load_rows(ids):
        return {i: i for i in ids}

    found = asyncio.run(retrieve_registry_by_need(
        service, [{"need_id": "stairs", "query": query, "origin_ids": []}],
        plan_language="en", load_rows=load_rows, condition_keywords=conditions,
    ))
    return found, vectors


def test_rows_recorded_for_this_patients_conditions_are_offered_first():
    found, _ = _offer(TKA_CONDITIONS)
    offered = found["needs"][0]["candidates"]
    ids = [c["exercise_id"] for c in offered]
    assert ids[:2] == ["KNEE_TKA_STAIR_TRAIN_001", "GER_FALL_STAIR_TRAIN_001"], ids
    fits = [c["condition_fit"] for c in offered]
    # Applicable, then unrecorded (REG-3: ranked lower, never above a fitting row), then fallback.
    order = {"applicable": 0, "not_recorded": 1, "other_conditions": 2}
    assert fits == sorted(fits, key=order.__getitem__), fits


def test_an_other_condition_row_is_only_a_disclosed_fallback():
    found, _ = _offer(TKA_CONDITIONS)
    offered = found["needs"][0]["candidates"]
    others = [c["exercise_id"] for c in offered if c["condition_fit"] == "other_conditions"]
    # 2 applicable + 2 unrecorded leave one slot of five: exactly one fallback, named.
    assert others == ["NEURO_BRAIN_GAIT_STAIR_001"], offered
    disclosed = found["audit"]["condition_fit"]["other_condition_fallback"]
    assert disclosed == [{"need_index": 0, "exercise_id": "NEURO_BRAIN_GAIT_STAIR_001"}]
    per_need = {c["exercise_id"]: c["condition_fit"] for c in found["audit"]["per_need"][0]["candidates"]}
    assert per_need["NEURO_BRAIN_GAIT_STAIR_001"] == "other_conditions"


def test_applicable_rows_beyond_the_ranking_depth_are_still_reached(monkeypatch):
    """The meaning ranking reads a bounded depth; rows applicable to the patient are ranked on their own."""
    import app.features.plan_generation.infrastructure.registry_retrieval as rr

    monkeypatch.setattr(rr, "FUSION_DEPTH", 3)
    found, vectors = _offer(TKA_CONDITIONS)
    ids = [c["exercise_id"] for c in found["needs"][0]["candidates"]]
    assert ids[:2] == ["KNEE_TKA_STAIR_TRAIN_001", "GER_FALL_STAIR_TRAIN_001"], ids
    assert ["GER_FALL_STAIR_TRAIN_001", "KNEE_TKA_STAIR_TRAIN_001"] in vectors.calls


def test_without_case_condition_keys_the_ranking_is_unchanged():
    """No key from the registry vocabulary: applicability cannot be judged, so nothing is demoted."""
    found, _ = _offer([])
    offered = found["needs"][0]["candidates"]
    assert [c["exercise_id"] for c in offered] == RECORDED_ORDER[:5]
    assert {c["condition_fit"] for c in offered} == {"not_assessed"}
    assert found["audit"]["condition_fit"]["assessed"] is False


def test_condition_keys_compare_by_identity_form_only():
    eligibility = RetrievalEligibility(plan_language="en", condition_keywords=frozenset({"Fall Risk"}))
    row = _rows()[-1]
    assert eligibility.condition_fit(row) == "applicable"


def test_recording_applicability_does_not_change_the_embedded_document():
    """No vector goes stale: the search document (and its hash) never reads applicability."""
    row = _rows()[0]
    bare = RegistrySearchRow(**{**row.__dict__, "applicable_conditions": ()})
    assert content_sha256(row) == content_sha256(bare)


def test_the_pipeline_passes_call_1_condition_keys_to_retrieval():
    """sources._registry_candidates hands Call 1's registry_targeting.condition_keywords to the repository."""
    from app.features.plan_generation.application.pipeline.sources import SourcesMixin

    seen = {}

    class Repo:
        async def registry_by_need(self, **kwargs):
            seen.update(kwargs)
            return {"needs": [], "exercises": [], "audit": {}}

    stage = SourcesMixin.__new__(SourcesMixin)
    stage._exercises = Repo()
    assessment = {
        "retrieval_needs": [{"need_id": "stairs", "query": "stair negotiation", "origin_ids": ["f1"]}],
        "registry_targeting": {"specialties": [], "body_regions": [], "condition_keywords": TKA_CONDITIONS},
    }
    asyncio.run(stage._registry_candidates(assessment, "en"))
    assert seen["condition_keywords"] == TKA_CONDITIONS


def test_a_delivered_other_condition_row_is_named_for_the_doctor():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        other_condition_exercise_findings,
    )
    from app.features.plan_generation.application.review_localization import finding_detail

    found, _ = _offer(TKA_CONDITIONS)
    plan = {"phases": [{"exercises": [
        {"exercise_id": "KNEE_TKA_STAIR_TRAIN_001", "need_id": "stairs", "name": "Stairs after TKA"},
        {"exercise_id": "NEURO_BRAIN_GAIT_STAIR_001", "need_id": "stairs", "name": "Stairs after brain injury"},
    ]}]}
    findings = other_condition_exercise_findings(plan, found["needs"])
    assert [(f["paths"], f["registry_id"], f["outcome"]) for f in findings] == [
        (["phases.0.exercises.1"], "NEURO_BRAIN_GAIT_STAIR_001", "DOCTOR_ATTENTION")]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(findings[0], language), language
    assert [r.code for r in c4_findings(findings, "en")] == ["REGISTRY_EXERCISE_OTHER_CONDITIONS"]


def test_the_internal_re_search_orders_by_the_same_patient_conditions():
    from app.features.plan_generation.application.pipeline.registry_refinement import refine_registry_gaps

    seen = {}

    class Repo:
        async def registry_by_need(self, **kwargs):
            seen.update(kwargs)
            return {"needs": [], "exercises": [], "audit": {}}

    asyncio.run(refine_registry_gaps(
        repo=Repo(), gaps=[{"need_id": "stairs", "external_query": {"search_intervention": "stair training"}}],
        by_need=[{"need_id": "stairs", "query": "stairs", "candidates": []}], candidates=[], language="en",
        initial_audit={"vector_state": "searched"}, condition_keywords=TKA_CONDITIONS,
    ))
    assert seen["condition_keywords"] == TKA_CONDITIONS
