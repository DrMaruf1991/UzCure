"""The doctor sees what the patient will receive before approving (2026-09-26).

The preview is built with the SAME mapping approval writes the patient's rows
with (application/patient_projection.py), so it cannot show one thing and
deliver another. It shows what the patient's plan screen shows: the current
phase, its exercise cards, goals and nutrition. The plan-level stop criteria,
emergency action and home monitoring were retired on 2026-10-01 and are not
previewed, even from a plan stored before then. Medicines are redacted
from the patient's plan and reach their record only as PENDING proposals the
doctor reconciles, so the preview says exactly that.
"""

from __future__ import annotations

from app.features.plan_generation.application.patient_projection import (
    patient_exercise_row,
    patient_preview,
)

PLAN = {
    "phases": [
        {"phase_number": 1, "phase_name": "Standing and transfers", "goal": "Stand safely", "duration_days": 21,
         "exercises": [{"name": "Sit to stand", "sets": 3, "reps": 8, "frequency": "3 days a week", "days_per_week": 3,
                        "precautions": "Use arm support", "instructions": "Stand up slowly"}]},
        {"phase_number": 2, "phase_name": "Walking", "goal": "Walk 100 m",
         "exercises": [{"name": "Walking with a cane", "duration_minutes": 20}]},
    ],
    "medication_schedule": [{"medication": "Aspirin", "dose": "100 mg"}, {"medication": "Metformin", "dose": "1000 mg"}],
    "goals": [{"text": "Walk outdoors without a cane", "kind": "primary"}],
    "diet_plan": {"additional_recommendations": ["Salt below 5 g a day"]},
}


def _media(path, exercise_id, exercise):
    return ("https://media.example/sit.mp4", None, "registry") if exercise.get("name") == "Sit to stand" else (None, None, None)


def _preview():
    return patient_preview(PLAN, media_for=_media, exercise_id_for=lambda phase_number, index, exercise: "EX-1", active_medications={"aspirin"})


def test_the_exercise_cards_are_exactly_what_approval_writes_for_the_current_phase():
    preview = _preview()
    assert [row["exercise_name"] for row in preview["exercises"]] == ["Sit to stand"]
    assert preview["exercises"][0] == patient_exercise_row(
        PLAN["phases"][0]["exercises"][0], phase_number=1, ex_index=0, exercise_id="EX-1",
        video_url="https://media.example/sit.mp4", thumbnail_url=None, video_source="registry",
    )
    assert preview["phase"]["phase_name"] == "Standing and transfers"
    assert preview["later_phases"] == 1


def test_goals_and_nutrition_are_carried():
    preview = _preview()
    assert preview["long_term_goals"] == ["Walk outdoors without a cane"]
    # The patient receives the whole diet plan object, as the patient view serves it.
    assert preview["diet"] == PLAN["diet_plan"]


def test_medicines_are_proposals_the_doctor_reconciles_not_patient_reminders():
    meds = {row["medication"]: row["state"] for row in _preview()["medications"]}
    assert meds == {"Aspirin": "already_in_record", "Metformin": "pending_reconciliation"}
    assert _preview()["medications_shown_to_patient"] is False


def test_the_endpoint_exists_for_the_reviewing_doctor():
    from app.features.plan_generation.api.routes import router

    assert any(getattr(route, "path", "").endswith("/jobs/{job_id}/patient-preview") for route in router.routes)
