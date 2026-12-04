"""ROOT FIT-1: an exact name match collapsed a need's offer to the one matching row.

Staging (engine 61743d5, hip job 092c21f0): Call 1's need query "bed to chair
transfer" (recorded sha256_16 e72c4be80debafca) equals the maintained name of
NEURO_BRAIN_TRANS_BED_CHAIR_001, a stroke/TBI row. `RegistryRetrievalService.
retrieve` (registry_retrieval.py:372 `order = exact or ranked`) offered that
single row and, because every query was resolved (:267), never embedded the
query: vector_state "not_needed_exact_identity". The author rejected the
stroke row and had no alternative; the need ended "no supported external
exercise" (audit H5). Hip standing_tolerance: 2 rows.

Invariant: an identity match says which row was named, never that it fits
(module docstring). The named row leads; ranked alternatives fill the need up
to top_k, and the query is ranked by meaning like any other.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.infrastructure.registry_retrieval import (
    RegistryRetrievalService,
    RetrievalEligibility,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    RegistrySearchRow,
    StaticRegistryRowSource,
)

QUERY = "bed to chair transfer"
ROWS = {
    "NEURO_BRAIN_TRANS_BED_CHAIR_001": ("Bed to chair transfer", ("stroke_ischemic", "tbi")),
    "ARTHR_TRANSFER_001": ("Transfer training with arthritis", ("rheumatoid_arthritis",)),
    "HIP_FX_SIT_STAND_001": ("Sit to stand after hip fracture", ("hip_fracture_postop",)),
    "OTV3_005": ("Toileting transfer training", ()),
    "GERV3_028": ("Chair transfer practice", ()),
    "WHEESEAT_011": ("Wheelchair seating transfer", ("spinal_cord_injury",)),
}
MEANING_ORDER = ["ARTHR_TRANSFER_001", "HIP_FX_SIT_STAND_001", "GERV3_028", "OTV3_005", "WHEESEAT_011",
                 "NEURO_BRAIN_TRANS_BED_CHAIR_001"]
HIP_CONDITIONS = ["hip_fracture_postop", "hip_hemiarthroplasty", "fall_risk", "copd_adl_limitation",
                  "dementia_mobility"]


class _Vectors:
    def coverage(self, *, model, version, expected):
        return {"current": len(expected), "stale": 0, "missing": 0}

    def rank(self, *, model, version, expected, query_vectors, depth):
        ranked = [(i, 1.0 - n / 100) for n, i in enumerate(MEANING_ORDER) if i in expected][:depth]
        return [list(ranked) for _ in query_vectors], {"current": len(expected), "stale": 0, "missing": 0}


class _Embedder:
    model = "test-embedding"

    def __init__(self):
        self.texts: list[str] = []

    async def embed(self, texts, *, purpose):
        self.texts.extend(texts)
        return [[1.0, 0.0] for _ in texts]


async def _run_sync(fn):
    return fn()


def _retrieve(conditions=(), query=QUERY):
    embedder = _Embedder()
    rows = [RegistrySearchRow(exercise_id=i, canonical_name=name, names={"en": name},
                              instruction_languages=frozenset({"en"}), applicable_conditions=c)
            for i, (name, c) in ROWS.items()]
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(rows), vectors=_Vectors(),
                                       embedder=embedder, top_k=5, run_sync=_run_sync)
    result = asyncio.run(service.retrieve(
        [query], eligibility=RetrievalEligibility(plan_language="en", condition_keywords=frozenset(conditions))))
    return result, embedder


def test_an_exact_name_match_leads_and_ranked_alternatives_fill_the_need():
    result, embedder = _retrieve()
    offered = [c.exercise_id for c in result.needs[0].candidates]
    assert offered[0] == "NEURO_BRAIN_TRANS_BED_CHAIR_001"
    assert len(offered) == 5, offered
    assert offered[1:] == ["ARTHR_TRANSFER_001", "HIP_FX_SIT_STAND_001", "GERV3_028", "OTV3_005"]
    assert embedder.texts == [QUERY]
    assert result.audit["vector_state"] == "searched"
    assert result.audit["per_need"][0]["lookup_route"] == "exact_maintained_identity"
    assert result.needs[0].candidates[0].identity_match == "exact_maintained_identity"
    assert result.needs[0].candidates[1].identity_match is None


def test_with_the_patients_conditions_a_named_other_condition_row_follows_fitting_ones():
    """FIT-1 with REG-1: the named stroke row is a disclosed fallback for a hip patient, not the whole offer."""
    result, _ = _retrieve(HIP_CONDITIONS)
    offered = [(c.exercise_id, c.condition_fit) for c in result.needs[0].candidates]
    assert offered[0] == ("HIP_FX_SIT_STAND_001", "applicable"), offered
    assert [f for _, f in offered] == ["applicable", "not_recorded", "not_recorded",
                                       "other_conditions", "other_conditions"], offered
    assert ("NEURO_BRAIN_TRANS_BED_CHAIR_001", "other_conditions") in offered


def test_an_exact_stored_id_still_leads_its_need():
    result, _ = _retrieve(query="NEURO_BRAIN_TRANS_BED_CHAIR_001")
    offered = [c.exercise_id for c in result.needs[0].candidates]
    assert offered[0] == "NEURO_BRAIN_TRANS_BED_CHAIR_001"
    assert result.audit["per_need"][0]["lookup_route"] == "exact_id"
