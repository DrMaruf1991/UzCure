"""Regression coverage for the patient-family API persistence boundary."""

from types import SimpleNamespace

from app.api.endpoints.caregivers import (
    CaregiverResponse,
    CaregiverUpdate,
    update_caregiver,
)
from app.models.caregiver import CaregiverLink
from app.models.patient import Patient


def _link(**overrides):
    values = {
        "id": 7,
        "caregiver_name": "Family member",
        "caregiver_phone": None,
        "relation_type": "parent",
        "can_view_progress": True,
        "can_view_exercises": True,
        "can_view_pain_reports": True,
        "can_receive_alerts": True,
        "can_message_doctor": False,
        "is_active": True,
        "accepted_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_caregiver_response_maps_persisted_relation_type_to_api_relationship():
    response = CaregiverResponse.model_validate(_link())
    assert response.relationship == "parent"


def test_caregiver_relationship_patch_updates_the_persisted_relation_type_column():
    patient = SimpleNamespace(id=3)
    caregiver = _link()

    class Query:
        def __init__(self, result):
            self.result = result

        def filter(self, *_args):
            return self

        def first(self):
            return self.result

    class DB:
        committed = False

        def query(self, model):
            if model is Patient:
                return Query(patient)
            if model is CaregiverLink:
                return Query(caregiver)
            raise AssertionError(f"unexpected model: {model}")

        def commit(self):
            self.committed = True

    db = DB()
    result = update_caregiver(
        caregiver_id=caregiver.id,
        data=CaregiverUpdate(relationship="child"),
        db=db,
        current_user=SimpleNamespace(id=11, role="patient"),
    )

    # Was {"message", "id"}: that dict does not satisfy the route's response_model
    # (CaregiverActionResponse requires `status`; it carries `caregiver_id`, not `id`), so
    # the real endpoint committed the change and answered 500. Calling the handler directly
    # bypassed response validation and pinned the broken shape.
    assert result == {
        "status": "updated",
        "message": "Caregiver updated",
        "caregiver_id": caregiver.id,
    }
    assert caregiver.relation_type == "child"
    assert not hasattr(caregiver, "relationship")
    assert db.committed is True
