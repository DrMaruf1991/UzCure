"""A doctor's registry selection is bound in English into an English master, and reviewed.

Locale audit D4 (2026-10-07): the edit bound the selected exercise in the job's
output language - the patient's (uz-cyrl) - into the English master, which the
presentations then treated as English source. And revise_master was built
without the selected row, so the new exercise had no reviewed binding (D3).
"""
import asyncio
from copy import deepcopy
from types import SimpleNamespace

from app.features.plan_generation.application import plan_presentations as p

INSTRUCTION = {"en": "Breathe in slowly through the nose.", "ru": "Медленно вдыхайте через нос.",
               "uz-Latn": "Burun orqali sekin nafas oling.", "uz-Cyrl": "Бурун орқали секин нафас олинг."}


def _registry():
    value = SimpleNamespace(
        exercise_id="canonical-2", canonical_name="Breathing exercise", registry_content_sha256="b" * 64,
        display_name_en="Breathing exercise", display_name_ru="Дыхательное упражнение",
        display_name_uz_latn="Nafas mashqi", display_name_uz="Nafas mashqi",
        display_name_uz_cyrl="Нафас машқи", evidence_source="Approved source",
        evidence_level="B", video_status="verified", has_verified_video=True,
        video_url="https://example.com/approved.mp4", instructions=dict(INSTRUCTION),
    )
    from tests.media_review_helpers import review_fixture_row
    return {"canonical-2": review_fixture_row(value)}


def _versioned(stored, requested):
    body = {k: deepcopy(v) for k, v in stored.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    stored.setdefault("__meta", {}).setdefault("artifact", {}).update(
        clinical_master=master, plan_presentations=p.empty_presentations(master, requested))
    return master


def test_the_edit_binds_the_selected_exercise_in_english_and_reviewed():
    from tests.unit.test_candidate_delivery_path_edit import _Jobs, _plan
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind

    stored = _plan()
    master = _versioned(stored, "uz-cyrl")
    jobs = _Jobs(stored)
    jobs._job.output_language = "uz-cyrl"
    edited = deepcopy(stored)
    added = deepcopy(edited["phases"][0]["exercises"][0])
    added.update(video_url="", has_video=False)
    edited["phases"][0]["exercises"].append(added)
    index = len(edited["phases"][0]["exercises"]) - 1
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=9, clinic_id=3, kind=ApprovalDecisionKind.EDIT, edited_result=edited,
        registry_selections={f"phases.0.exercises.{index}": "canonical-2"},
        edited_language="en", expected_master_revision=master["revision"],
    )
    asyncio.run(EditPlanUseCase(jobs, lambda ids: _registry()).execute(decision))
    current = jobs.written["__meta"]["clinical_master"]
    row = current["plan"]["phases"][0]["exercises"][index]
    # The English master holds the registry's English, never the patient's language.
    assert row["name"] == "Breathing exercise"
    binding = current["registry_text_bindings"][f"phases.0.exercises.{index}.name"]
    assert binding["state"] == "BOUND" and binding["registry_id"] == "canonical-2"
    assert binding["text_by_language"]["uz-cyrl"] == "Нафас машқи"
