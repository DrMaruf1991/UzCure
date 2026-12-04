from datetime import datetime, timezone
from types import SimpleNamespace

from app.models.patient import Patient
from app.models.audit_log import AuditLog
from app.models.territory import (
    CareOrganization,
    CareOrganizationMember,
    TerritorialAssignment,
    TerritorialAssignmentEvent,
    Territory,
)
from app.services.territorial_assignment import ensure_assignment_for_delivered_plan


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *_args):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return list(self.rows)


class _Db:
    def __init__(self, rows):
        self.rows = {model: list(batches) for model, batches in rows.items()}
        self.added = []
        self.flushes = 0

    def query(self, model):
        batches = self.rows.setdefault(model, [])
        return _Query(batches.pop(0) if batches else [])

    def add(self, value):
        self.added.append(value)

    def flush(self):
        self.flushes += 1
        if self.added and isinstance(self.added[-1], TerritorialAssignment):
            self.added[-1].id = 91


def test_delivery_resolution_creates_assignment_and_chain_of_custody():
    now = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)
    db = _Db(
        {
            TerritorialAssignment: [[]],
            Patient: [[SimpleNamespace(id=7, region_code="samarkand_rural_03")]],
            Territory: [[SimpleNamespace(id=11)]],
            CareOrganization: [[SimpleNamespace(id=13)]],
            CareOrganizationMember: [
                [SimpleNamespace(user_id=17, is_active=True, effective_from=now, effective_to=None)],
                [SimpleNamespace(user_id=19, is_active=True, effective_from=now, effective_to=None)],
            ],
        }
    )

    result = ensure_assignment_for_delivered_plan(
        db, patient_id=7, actor_user_id=23, now=now
    )

    assert result.status == "created"
    assert result.assignment_id == 91
    assignment = next(value for value in db.added if isinstance(value, TerritorialAssignment))
    event = next(value for value in db.added if isinstance(value, TerritorialAssignmentEvent))
    assert assignment.organization_id == 13
    assert assignment.gp_user_id == 17
    assert assignment.nurse_user_id == 19
    assert assignment.handover_state == "treatment_center"
    assert assignment.created_by_user_id == 23
    assert event.assignment_id == 91
    assert event.event_type == "created"
    assert event.reason == "plan_delivered_region_code_resolution"


def test_delivery_resolution_fails_closed_when_serving_organization_is_ambiguous():
    db = _Db(
        {
            TerritorialAssignment: [[]],
            Patient: [[SimpleNamespace(id=7, region_code="samarkand_rural_03")]],
            Territory: [[SimpleNamespace(id=11)]],
            CareOrganization: [[SimpleNamespace(id=13), SimpleNamespace(id=14)]],
        }
    )

    result = ensure_assignment_for_delivered_plan(db, patient_id=7, actor_user_id=23)

    assert result.status == "organization_unresolved"
    assert len(db.added) == 1
    assert isinstance(db.added[0], AuditLog)
    assert db.added[0].success == "false"
    assert "status=organization_unresolved" in db.added[0].detail
    assert db.flushes == 1


def test_delivery_resolution_is_idempotent_for_an_active_assignment():
    db = _Db({TerritorialAssignment: [[SimpleNamespace(id=55)]]})

    result = ensure_assignment_for_delivered_plan(db, patient_id=7, actor_user_id=23)

    assert result.status == "existing"
    assert result.assignment_id == 55
    assert db.added == []


def test_two_current_gps_leave_the_post_vacant_rather_than_picking_one():
    """§E: the module exists so "who is responsible for this patient now?" has
    one answer. Two active GPs in the serving organisation is not an answer, and
    silently taking the first row would produce a confident wrong one — a patient
    followed by a doctor who never knew they had them.

    The organisation-level ambiguity is already pinned; the MEMBER-level
    ambiguity was not, so `_current_member_id` returning the first of two would
    have passed every test.
    """
    now = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)
    db = _Db(
        {
            TerritorialAssignment: [[]],
            Patient: [[SimpleNamespace(id=7, region_code="samarkand_rural_03")]],
            Territory: [[SimpleNamespace(id=11)]],
            CareOrganization: [[SimpleNamespace(id=13)]],
            CareOrganizationMember: [
                [
                    SimpleNamespace(user_id=17, is_active=True, effective_from=now, effective_to=None),
                    SimpleNamespace(user_id=18, is_active=True, effective_from=now, effective_to=None),
                ],
                [SimpleNamespace(user_id=19, is_active=True, effective_from=now, effective_to=None)],
            ],
        }
    )

    result = ensure_assignment_for_delivered_plan(db, patient_id=7, actor_user_id=23, now=now)
    assignment = next(value for value in db.added if isinstance(value, TerritorialAssignment))

    assert result.status == "created", "an ambiguous GP must not block the assignment itself"
    assert assignment.gp_user_id is None
    # The nurse is unambiguous and is still resolved: one vacant post does not
    # cost the patient the other half of their care team.
    assert assignment.nurse_user_id == 19


def test_a_member_whose_posting_has_ended_is_not_the_current_one():
    """Membership is effective-dated because postings end. A nurse who left in
    June must not be assigned a patient discharged in August."""
    now = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)
    ended = datetime(2026, 6, 1, tzinfo=timezone.utc)
    db = _Db(
        {
            TerritorialAssignment: [[]],
            Patient: [[SimpleNamespace(id=7, region_code="samarkand_rural_03")]],
            Territory: [[SimpleNamespace(id=11)]],
            CareOrganization: [[SimpleNamespace(id=13)]],
            CareOrganizationMember: [
                [SimpleNamespace(user_id=17, is_active=True, effective_from=ended, effective_to=None)],
                [
                    SimpleNamespace(
                        user_id=19, is_active=True, effective_from=ended, effective_to=ended
                    )
                ],
            ],
        }
    )

    result = ensure_assignment_for_delivered_plan(db, patient_id=7, actor_user_id=23, now=now)
    assignment = next(value for value in db.added if isinstance(value, TerritorialAssignment))

    assert result.status == "created"
    assert assignment.gp_user_id == 17, "an open-ended posting is still current"
    assert assignment.nurse_user_id is None, "a posting that ended in June is not current in August"
