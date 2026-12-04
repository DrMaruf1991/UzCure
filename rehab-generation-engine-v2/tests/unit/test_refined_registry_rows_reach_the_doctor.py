"""ROOT FIT-2: rows the internal re-search found for an unmet need were discarded.

Staging (engine 61743d5): Call 2 declared a need NO_INTERNAL_FIT / PARTIAL
with a refined query; `refine_registry_gaps` re-searched the registry and
FOUND rows the author had never seen - ARDS job 100cedf4 phone_communication:
NEW_CANDIDATES SPEELANG_018, SPEELANG_006, STROKE_VOICE_001,
NEURO_ARTIC_THERAPY_001, SWAL_LSVT_LOUD_001; hip job 092c21f0 chair_transfer:
ARTHR_TRANSFER_001. `_fill_registry_gaps` (candidate_pipeline.py:5264-5296)
received them as `refined` and never read it: every such need was withheld as
`no_supported_external_exercise` and the doctor was told "no exercise in the
internal library fits" while the library had just returned rows for it.

Invariant: under the three-call contract the author is not asked again, so a
row the re-search found reaches the doctor - named with the need, offered in
the plan's pool for the doctor to add - and the need is never reported as
having no library fit. Rows the author already declined stay declined.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

NEED = "phone_communication"
FOUND = ["SPEELANG_018", "SPEELANG_006", "STROKE_VOICE_001"]


def _fill(refined, receipts=()):
    outcome = SimpleNamespace(registry_targeting={"internal_refinement": list(receipts)}, findings=[])
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    by_need = [{"need_id": NEED, "query": "sustained phone speaking", "candidates": []}]
    gaps = [{"need_id": NEED, "reason": "", "external_query": {"search_intervention": "voice"}}]
    asyncio.run(pipe._fill_registry_gaps(
        outcome=outcome, gaps=gaps, by_need=by_need, authored={"plan": {"phases": []}}, statements=[],
        pack=[], assessment={}, target_language="en", signal=None, refined=refined, candidates=[],
        need_decisions={}))
    return outcome


def test_rows_found_by_the_re_search_reach_the_doctor():
    refined = [{"need_id": NEED, "candidates": [{"exercise_id": i, "rank": n + 1} for n, i in enumerate(FOUND)]}]
    outcome = _fill(refined, [{"need_id": NEED, "state": "NEW_CANDIDATES", "new_registry_ids": FOUND,
                                "previously_rejected_registry_ids": []}])
    withheld = {g["need_id"]: g for g in outcome.registry_targeting["gaps_withheld"]}
    assert withheld[NEED]["reason"] == "internal_rows_found_after_authoring"
    assert withheld[NEED]["registry_ids"] == FOUND
    [finding] = [f for f in outcome.findings if f["kind"] == "registry_gap_library_rows_found"]
    assert finding["registry_ids"] == FOUND and finding["outcome"] == "DOCTOR_ATTENTION"
    assert finding["paths"] == [f"need_decisions.{NEED}"]
    assert not [f for f in outcome.findings if f["kind"] == "registry_gap_exercise_withheld"]


def test_rows_the_author_already_declined_are_not_presented_as_new():
    """RECONSIDERATION only: the re-search returned exactly the row the author rejected."""
    refined = [{"need_id": NEED, "candidates": [{"exercise_id": "STROKE_VOICE_001", "rank": 1}]}]
    outcome = _fill(refined, [{"need_id": NEED, "state": "RECONSIDERATION_REQUIRED", "new_registry_ids": [],
                                "previously_rejected_registry_ids": ["STROKE_VOICE_001"]}])
    withheld = {g["need_id"]: g["reason"] for g in outcome.registry_targeting["gaps_withheld"]}
    # After the merge with EXT (064cdeb) the reason is the need's search receipt; this harness
    # plans no external search, so the receipt says so (the constant no_supported_external_exercise
    # is retired: it claimed a search that never ran).
    assert withheld[NEED] == "external_search_not_planned"
    assert not [f for f in outcome.findings if f["kind"] == "registry_gap_library_rows_found"]


def test_a_need_with_no_refined_rows_keeps_its_disclosure():
    outcome = _fill([])
    withheld = {g["need_id"]: g["reason"] for g in outcome.registry_targeting["gaps_withheld"]}
    # After the merge with EXT (064cdeb) the reason is the need's search receipt; this harness
    # plans no external search, so the receipt says so (the constant no_supported_external_exercise
    # is retired: it claimed a search that never ran).
    assert withheld[NEED] == "external_search_not_planned"


def test_the_finding_speaks_every_plan_language():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import finding_detail

    refined = [{"need_id": NEED, "candidates": [{"exercise_id": i} for i in FOUND]}]
    outcome = _fill(refined, [{"need_id": NEED, "state": "NEW_CANDIDATES", "new_registry_ids": FOUND,
                                "previously_rejected_registry_ids": []}])
    [finding] = [f for f in outcome.findings if f["kind"] == "registry_gap_library_rows_found"]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, language), language
    assert [r.code for r in c4_findings([finding], "en")] == ["REGISTRY_GAP_LIBRARY_ROWS_FOUND"]
