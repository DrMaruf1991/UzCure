from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.api.endpoints import doctor_patient


def test_unassign_marks_assignment_inactive_instead_of_delete():
    db = MagicMock()
    assignment = SimpleNamespace(
        doctor_id=7,
        patient_id=4,
        clinic_id=1,
        status="active",
        assigned_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        episode_started_at=None,
        episode_ended_at=None,
        ended_reason=None,
    )
    db.query.return_value.filter.return_value.all.return_value = [assignment]

    current_user = SimpleNamespace(id=7, role="doctor")

    with patch.object(doctor_patient, "get_user_id_as_int", return_value=7), patch.object(
        doctor_patient,
        "get_patient_or_404",
        return_value=SimpleNamespace(id=4),
    ):
        result = doctor_patient.unassign_patient(
            patient_id=4,
            current_user=current_user,
            db=db,
            clinic_id=1,
        )

    assert result["status"] == "unassigned"
    assert assignment.status == "inactive"
    assert assignment.episode_ended_at is not None
    assert assignment.ended_reason == "unassigned"
    db.delete.assert_not_called()
    db.commit.assert_called_once()
