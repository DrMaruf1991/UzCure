from copy import deepcopy
import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.canonical_plan_edit import bind_doctor_registry_selections
from app.features.plan_generation.application.media_binding import rebind_positional_metadata
from app.features.plan_generation.infrastructure.plan_writer import _build_provenance_resolver
from app.features.plan_generation.domain import JobNotApprovable


def registry(video_status="verified"):
    value = SimpleNamespace(
        # A production registry row carries its content digest (exercise_repo._row_to_registry).
        exercise_id="canonical-2", canonical_name="Breathing exercise", registry_content_sha256="b" * 64,
        display_name_en="Breathing exercise", display_name_ru="Дыхательное упражнение",
        display_name_uz_latn="Nafas mashqi", display_name_uz="Nafas mashqi",
        display_name_uz_cyrl="Нафас машқи", evidence_source="Approved source",
        evidence_level="B", video_status=video_status,
        has_verified_video=video_status == "verified",
        video_url="https://example.com/approved.mp4" if video_status == "verified" else None,
    )
    from tests.media_review_helpers import review_fixture_row
    return {"canonical-2": review_fixture_row(value)}


@pytest.mark.parametrize("language,name", [
    ("en", "Breathing exercise"), ("ru", "Дыхательное упражнение"),
    ("uz", "Nafas mashqi"), ("uz-Cyrl", "Нафас машқи"),
])
def test_added_registry_identity_survives_edit_and_plan_writer(language, name):
    original = {"phases": [{"phase_number": 1, "exercises": [{"name": "Existing"}]}],
                "__meta": {"exercise_provenance": [{"phase_number": 1, "index": 0, "name": "Existing", "exercise_id": "canonical-1"}]}}
    edited = deepcopy(original)
    edited["phases"][0]["exercises"].append({"name": "Untrusted spelling", "sets": 2,
        "exercise_id": "canonical-2", "evidence_source": "Untrusted source"})
    rebind_positional_metadata(original, edited)
    # Reproduces the measured hole before explicit server binding.
    assert _build_provenance_resolver(edited)(1, 1, edited["phases"][0]["exercises"][1]) == ""
    bind_doctor_registry_selections(edited, {"phases.0.exercises.1": "canonical-2"}, registry(), language)
    added = edited["phases"][0]["exercises"][1]
    resolve = _build_provenance_resolver(edited)
    assert resolve(1, 0, edited["phases"][0]["exercises"][0]) == "canonical-1"
    assert resolve(1, 1, added) == "canonical-2"
    assert added["name"] == name
    assert added["sets"] == 2
    # REWRITTEN for REG-2 (staging 092c21f0: a row's catalogue label served as the
    # patient's evidence): the selected row's label is its provenance, and the
    # untrusted submitted value never survives.
    assert added["evidence_source"] == ""
    assert added["registry_provenance"]["catalogue_evidence_source"] == "Approved source"
    assert edited["__meta"]["exercise_provenance"][-1]["registry_provenance"]["registry_id"] == "canonical-2"
    # A Doctor-added registry exercise keeps its reviewed association but not
    # the catalogue address (P3 native gateway root): no raw video is bound.
    assert added["video_url"] is None and added["media_state"] == "unavailable"
    assert edited["__meta"]["safety"]["media_bindings"][0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert edited["__meta"]["safety"]["media_bindings"][0]["claim_path"] == "phases.0.exercises.1"
    assert len(original["phases"][0]["exercises"]) == 1


@pytest.mark.parametrize("state,expected", [("not_required", "not_required"), ("unavailable", "unavailable")])
def test_no_video_does_not_block_doctor_addition(state, expected):
    draft = {"phases": [{"phase_number": 1, "exercises": [{"name": "Draft"}]}]}
    bind_doctor_registry_selections(draft, {"phases.0.exercises.0": "canonical-2"}, registry(state), "en")
    assert draft["phases"][0]["exercises"][0]["media_state"] == expected
    assert not draft["phases"][0]["exercises"][0]["has_video"]


@pytest.mark.parametrize("selection", [
    {"phases.0.exercises.0": "absent"}, {"__meta": "canonical-2"},
    {"phases.99.exercises.0": "canonical-2"}, {"phases.-1.exercises.0": "canonical-2"},
])
def test_unapproved_identity_and_invalid_paths_are_refused(selection):
    with pytest.raises(JobNotApprovable):
        bind_doctor_registry_selections({"phases": []}, selection, registry(), "en")


@pytest.mark.parametrize("approved", [True, False])
def test_selection_through_whole_edit_use_case(approved):
    from tests.unit.test_candidate_delivery_path_edit import _Jobs, _plan
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
    from tests.features.plan_generation.api.current_plan_fixture import edit_fields
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    # As production stores it: the English master and its four presentations.
    stored = current_presentations(_plan())
    jobs = _Jobs(stored)
    jobs._job.output_language = "ru"
    edited = deepcopy(stored)
    added = deepcopy(edited["phases"][0]["exercises"][0])
    added["video_url"] = ""
    added["has_video"] = False
    edited["phases"][0]["exercises"].append(added)
    index = len(edited["phases"][0]["exercises"]) - 1
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=9, clinic_id=3, kind=ApprovalDecisionKind.EDIT,
        edited_result=edited,
        registry_selections={f"phases.0.exercises.{index}": "canonical-2"},
        # The edit names the English view it was made in (rec-web masterEditFields).
        **edit_fields(stored),
    )
    calls = []
    def lookup(ids):
        calls.append(ids)
        return registry() if approved else {}
    if not approved:
        with pytest.raises(JobNotApprovable) as refused:
            asyncio.run(EditPlanUseCase(jobs, lookup).execute(decision))
        assert refused.value.reason == "REGISTRY_EXERCISE_NOT_AVAILABLE"
        assert jobs.written is None
    else:
        asyncio.run(EditPlanUseCase(jobs, lookup).execute(decision))
        row = jobs.written["phases"][0]["exercises"][index]
        # One English master: the plan body holds the registry's English name,
        # and the reader's Russian is the registry's reviewed text bound to it
        # for the Russian presentation (test_a_doctor_registry_selection_keeps_the_master_english).
        assert row["name"] == "Breathing exercise"
        binding = jobs.written["__meta"]["clinical_master"]["registry_text_bindings"][f"phases.0.exercises.{index}.name"]
        assert binding["registry_id"] == "canonical-2"
        assert binding["text_by_language"]["ru"] == "Дыхательное упражнение"
        phase_number = jobs.written["phases"][0]["phase_number"]
        assert _build_provenance_resolver(jobs.written)(phase_number, index, row) == "canonical-2"
    assert calls == [{"canonical-2"}]
