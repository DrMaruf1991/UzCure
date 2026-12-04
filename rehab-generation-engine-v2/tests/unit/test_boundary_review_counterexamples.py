"""Executed counterexamples to the independent static boundary review."""
import asyncio
from copy import deepcopy

import pytest

from tests.unit.test_doctor_review_survives_public_projection import _stored_public_plan
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import _EditRepo, _edit
from app.features.plan_generation.application.approval_use_case import EditPlanUseCase, exercise_drafts_awaiting_doctor


def test_same_registry_exercise_in_another_phase_does_not_inherit_draft_question():
    result = _stored_public_plan()
    artifact = result["__meta"]["artifact"]
    artifact["exercise_drafts"] = {"phases.0.exercises.0": artifact["exercise_drafts"]["phases.0.exercises.0"]}
    result["phases"].append({**deepcopy(result["phases"][0]), "phase_number": 2,
                             "exercises": [deepcopy(result["phases"][0]["exercises"][0])]})
    result["__meta"]["exercise_provenance"].append({**deepcopy(result["__meta"]["exercise_provenance"][0]), "phase_number": 2})
    assert exercise_drafts_awaiting_doctor(result) == ["phases.0.exercises.0"]
    repo = _EditRepo(result)
    edited = deepcopy(result)
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert exercise_drafts_awaiting_doctor(repo.updated) == ["phases.0.exercises.0"]
    repo = _EditRepo(result)
    edited = deepcopy(result)
    del edited["phases"][0]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert exercise_drafts_awaiting_doctor(repo.updated) == []


def test_client_registry_id_cannot_clear_unresolved_server_draft_identity():
    result = _stored_public_plan()
    result["__meta"]["exercise_provenance"] = []
    repo = _EditRepo(result)
    edited = deepcopy(result)
    edited["phases"][0]["exercises"][0]["registry_id"] = "FORGED-DIFFERENT-ID"
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert exercise_drafts_awaiting_doctor(repo.updated) == ["phases.0.exercises.0", "phases.0.exercises.1"]


def test_public_projection_and_reorder_keep_original_artifact_signature():
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature
    from app.features.plan_generation.infrastructure.plan_writer import verified_pipeline_signature
    from app.features.plan_generation.api.routes import _clinical_result_view
    result = _stored_public_plan()
    artifact = result["__meta"]["artifact"]
    artifact["artifact_signature"] = artifact_signature(artifact)
    expected = verified_pipeline_signature(result)
    _clinical_result_view(result)
    assert verified_pipeline_signature(result) == expected
    repo = _EditRepo(result)
    edited = deepcopy(result)
    del edited["phases"][0]["exercises"][0]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert verified_pipeline_signature(repo.updated) == expected


def test_existing_confirmation_moves_with_its_surviving_occurrence():
    result = _stored_public_plan()
    from app.features.plan_generation.application.review_binding import exercise_subject
    # A confirmation as the server records it: bound to the exercise it confirmed (P4).
    result["__meta"]["exercise_confirmations"] = {"phases.0.exercises.1": {
        "exercise_id": "EX-2", "doctor_id": 9, "revision": 1,
        "subject_fingerprint": exercise_subject(result, "phases.0.exercises.1")}}
    repo = _EditRepo(result)
    edited = deepcopy(result)
    del edited["phases"][0]["exercises"][0]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert exercise_drafts_awaiting_doctor(repo.updated) == []


def test_an_approval_signed_with_monitoring_rules_before_their_retirement_still_verifies(monkeypatch):
    """A plan approved before 2026-10-01 signed its compiled home-monitoring
    rules into its delivery view. The section is retired and nothing acts on
    those rules, but the signature still covers them: delivery reads them back
    verbatim from the approval record, so the old approval verifies and a
    change to what the patient would receive is still refused."""
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter, delivery_view, DELIVERY_APPROVAL_KEY
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature
    phases = [{"phase_number": 1, "exercises": [{"name": "Activity"}]}]
    signed_rules = [{"dedupe_key": "heart_rate|bpm", "parameter": "heart_rate", "unit": "bpm",
        "cadence": "daily", "min_value": "5", "max_value": 110, "trend_window": 3,
        "trend_direction": "either", "evidence_ids": ["12345678"]}]
    view = delivery_view(subject={"patient_id": 2, "clinic_id": 3}, media_bindings=[], phases=phases,
                         verdict="proceed", legacy_signed_rules=signed_rules)
    assert view["monitoring"] == signed_rules
    plan = {"verdict": "proceed", DELIVERY_APPROVAL_KEY: {
        "subject": {"patient_id": 2, "clinic_id": 3}, "monitoring": signed_rules,
        "monitoring_schema_version": 2,
        "content_signature": artifact_signature(view), "approved_by": 9,
        "approved_at": "2026-09-29T00:00:00+00:00", "verdict": "proceed", "media_bindings": []}}
    writer = SqlPlanWriter(None)
    monkeypatch.setattr(writer, "_persisted_phases", lambda **kw: phases)
    writer._refuse_undelivered_candidate(plan_id=1, patient_id=2, clinic_id=3, ai_raw=plan)
    monkeypatch.setattr(writer, "_persisted_phases", lambda **kw: [{**phases[0], "exercises": [{"name": "Other"}]}])
    with pytest.raises(ValueError, match="signature"):
        writer._refuse_undelivered_candidate(plan_id=1, patient_id=2, clinic_id=3, ai_raw=plan)


def test_a_new_approval_signs_no_monitoring_block():
    """A plan approved after the retirement signs no monitoring rules at all."""
    from app.features.plan_generation.infrastructure.plan_writer import delivery_view

    view = delivery_view(subject={"patient_id": 2, "clinic_id": 3}, media_bindings=[],
                         phases=[{"phase_number": 1, "exercises": []}], verdict="proceed")
    assert "monitoring" not in view
