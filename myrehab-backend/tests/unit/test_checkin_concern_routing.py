from types import SimpleNamespace
from unittest.mock import MagicMock

from app.api.endpoints.checkin import notify_clinician


def test_patient_concern_does_not_claim_alert_without_assignment():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    assert notify_clinician(db, 20, "patient description", 3, 42) is False
    db.add.assert_not_called()


def test_patient_concern_creates_exactly_one_neutral_review_alert():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=8)

    assert notify_clinician(db, 20, "patient description", 3, 42) is True
    db.add.assert_called_once()
    message = db.add.call_args.args[0]
    assert message.doctor_patient_id == 8
    assert message.sender_id == 42
    assert message.trigger_type == "patient_reported_concern"
    assert "requires review" in message.content
    assert "urgent" not in message.content.lower()
