from app.schemas.responses import CaregiverPatientProgressResponse


# The oracle used to be completed 0 / total 0 / rate 0, which encoded the defect: a patient with
# nothing scheduled was reported as 0% compliant. That case is now rate None, covered by
# tests/unit/test_caregiver_progress_no_data_truth.py; this test keeps the measured-rate wire shape.
def test_caregiver_progress_response_preserves_the_handler_wire_contract():
    response = CaregiverPatientProgressResponse.model_validate(
        {
            "patient_id": 42,
            "current_streak": 0,
            "total_points": 0,
            "level": 1,
            "recent_compliance": {"completed": 3, "total": 4, "rate": 75},
        }
    )

    assert response.model_dump() == {
        "patient_id": 42,
        "current_streak": 0,
        "total_points": 0,
        "level": 1,
        "recent_compliance": {"completed": 3, "total": 4, "rate": 75.0},
    }
