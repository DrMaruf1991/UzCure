"""An as-needed dose can be logged; a clockless scheduled one is never activated.

Two halves of the same defect, found on staging 2026-09-22. A generated plan's
medications carry a cadence label and no clock times, because the generator is
forbidden to invent them. Reconciliation then accepted them anyway:

  Paracetamol "as needed"  -> active, no slots, /take rejects every slot
  Metformin  "twice daily" -> active, no slots, /take rejects every slot

Both looked prescribed on the patient's screen and neither could be taken. They
are not the same problem, though, and the fixes differ:

  * PRN has no clock because it does not need one. `/take` accepts it with no
    slot and stamps the minute the dose happened.
  * A scheduled drug with no clock is inert -- no reminder, no slot, no way to
    log it. Activation is refused until a clinician sets the times.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.api.endpoints import patient_medications
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.patient_medication import PatientMedication
from app.models.user import User
from app.services.medication_schedule import (
    medication_is_as_needed,
    medication_schedule_requires_configuration,
)
from app.services.prescription_time import as_needed


class _Query:
    def __init__(self, value):
        self.value = value

    def filter(self, *args):
        return self

    def first(self):
        return self.value


class _DB:
    def __init__(self, medication, existing=None):
        self.medication = medication
        self.existing = existing
        self.added = []
        self.committed = False

    def query(self, model):
        return _Query(self.medication if model is PatientMedication else self.existing)

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.committed = True

    def refresh(self, value):
        value.id = 91


def _med(**overrides) -> PatientMedication:
    fields = {
        "id": 22,
        "patient_id": 31,
        "clinic_id": 4,
        "drug_name": "Paracetamol",
        "dose": "500 mg",
        "dose_times": [],
        "frequency": "as needed",
        "is_active": True,
    }
    fields.update(overrides)
    return PatientMedication(**fields)


def _patient_user(monkeypatch):
    patient = type("PatientRef", (), {"id": 31})()
    monkeypatch.setattr(patient_medications, "_get_self_patient", lambda *args: patient)
    return User(id=41, phone="+998900000041", role="patient", is_active=True)


# --- the wording ----------------------------------------------------------


@pytest.mark.parametrize(
    "frequency",
    [
        "as needed",
        "As Needed",
        "PRN",
        "if required",
        "kerak bo'lganda",  # plain quote, as a doctor types it
        "kerak boʻlganda",  # turned comma, as the generator normalises it
        "по требованию",
        "при необходимости",
    ],
)
def test_written_prn_wording_is_recognised(frequency):
    assert as_needed(frequency) is True


@pytest.mark.parametrize(
    "frequency",
    ["twice daily", "as directed", "", None, "once daily at night", "when it hurts a lot"],
)
def test_unwritten_wording_never_becomes_prn(frequency):
    """Same rule as the rest of this module: only what the record says."""
    assert as_needed(frequency) is False


def test_written_clocks_outrank_a_loose_as_needed_label():
    """A record naming both is a scheduled course; the times are the specific claim."""
    med = _med(frequency="as needed", dose_times=["08:00"])
    assert medication_is_as_needed(med) is False


# --- taking a PRN dose ----------------------------------------------------


def test_a_prn_dose_is_logged_without_naming_a_slot(monkeypatch):
    med = _med()
    db = _DB(med)
    user = _patient_user(monkeypatch)

    before = datetime.now(patient_medications.CLINIC_TZ)
    response = patient_medications.take_medication(
        med_id=22, slot=None, current_user=user, db=db, clinic_id=4
    )
    after = datetime.now(patient_medications.CLINIC_TZ)

    assert response.status == "taken"
    assert db.committed is True
    (log,) = db.added
    assert isinstance(log, MedicationIntakeLog)
    # Stamped with the minute it happened, so the day's PRN doses stay distinct
    # under the existing (medication, date, slot) uniqueness.
    assert log.slot in {before.strftime("%H:%M"), after.strftime("%H:%M")}
    assert len(log.slot) == 5


def test_a_scheduled_medication_still_requires_its_slot(monkeypatch):
    """Omitting the slot must not become a way to log an unscheduled dose."""
    med = _med(drug_name="Metformin", frequency="twice daily")
    db = _DB(med)
    user = _patient_user(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        patient_medications.take_medication(
            med_id=22, slot=None, current_user=user, db=db, clinic_id=4
        )

    assert exc.value.status_code == 422
    assert not db.added and not db.committed


def test_the_same_prn_dose_is_not_logged_twice_in_one_minute(monkeypatch):
    """A double tap is the one repeat worth rejecting; a second dose later is not."""
    med = _med()
    now_minute = datetime.now(patient_medications.CLINIC_TZ).strftime("%H:%M")
    existing = MedicationIntakeLog(
        id=90, medication_id=22, patient_id=31, clinic_id=4, slot=now_minute
    )
    db = _DB(med, existing)
    user = _patient_user(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        patient_medications.take_medication(
            med_id=22, slot=None, current_user=user, db=db, clinic_id=4
        )

    assert exc.value.status_code == 409
    assert not db.committed


def test_a_prn_medication_asks_no_one_to_configure_a_clock():
    """The patient's screen must not demand times that will never exist."""
    assert medication_schedule_requires_configuration(_med()) is False
    assert patient_medications._to_patient_response(_med())[
        "schedule_requires_configuration"
    ] is False


def test_a_prn_medication_schedules_no_dose_and_fires_no_reminder():
    """Exempting PRN from configuration must not smuggle it into the reminder job."""
    from app.services.medication_schedule import medication_slots_on, slot_local_date

    assert medication_slots_on(_med(), slot_local_date()) == []


# --- activating a clockless medication ------------------------------------


def test_activation_is_refused_for_a_medication_nobody_could_take():
    med = _med(drug_name="Metformin", frequency="twice daily")

    with pytest.raises(HTTPException) as exc:
        patient_medications._assert_schedulable([med], acknowledged=False, doctor_id=7)

    assert exc.value.status_code == 422
    assert exc.value.code == "MEDICATION_SCHEDULE_REQUIRES_CONFIGURATION"
    # The doctor is told which row to fix, not merely that something is wrong --
    # by id, because the message is logged and a drug name is PHI.
    assert exc.value.details == [med.id]
    assert "Metformin" not in str(exc.value.detail)


def test_a_rejected_batch_names_every_offender_and_activates_none():
    """The bulk path takes no per-drug payload, so the error must carry the list."""
    blocked = [
        _med(id=1, drug_name="Metformin", frequency="twice daily"),
        _med(id=2, drug_name="Aspirin", frequency="as directed"),
    ]
    allowed = _med(id=3, drug_name="Paracetamol", frequency="as needed")

    with pytest.raises(HTTPException) as exc:
        patient_medications._assert_schedulable(
            [*blocked, allowed], acknowledged=False, doctor_id=7
        )

    assert set(exc.value.details) == {1, 2}


def test_activation_is_allowed_once_the_clocks_are_set():
    med = _med(drug_name="Metformin", frequency="twice daily", dose_times=["08:00", "20:00"])
    patient_medications._assert_schedulable([med], acknowledged=False, doctor_id=7)  # does not raise


def test_a_prn_medication_activates_without_clocks():
    patient_medications._assert_schedulable(
        [_med()], acknowledged=False, doctor_id=7
    )  # does not raise


def test_an_anchored_interval_course_is_not_mistaken_for_a_broken_schedule():
    """Every-other-day resolves on its anchor, not on today; the guard must agree.

    `medication_slots_on` is False on the off days of such a course, so a guard
    written against it would refuse a perfectly valid prescription every second
    day. This asserts the guard reads the schedule, not the calendar.
    """
    med = _med(
        drug_name="Methotrexate",
        frequency="every other day",
        dose_times=["09:00"],
        start_date=datetime.now(timezone.utc) - timedelta(days=1),
    )
    patient_medications._assert_schedulable([med], acknowledged=False, doctor_id=7)  # does not raise


def test_a_finished_prn_course_is_not_takeable(monkeypatch):
    """PRN skips `medication_slots_on`, so the course window is enforced here.

    Without this the only gate left is `is_active`, and a course that ended
    last week stays loggable until somebody remembers to switch the row off.
    """
    med = _med(
        start_date=datetime.now(timezone.utc) - timedelta(days=30),
        end_date=datetime.now(timezone.utc) - timedelta(days=7),
    )
    db = _DB(med)
    user = _patient_user(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        patient_medications.take_medication(
            med_id=22, slot=None, current_user=user, db=db, clinic_id=4
        )

    assert exc.value.status_code == 422
    assert not db.added and not db.committed


def test_a_running_prn_course_is_takeable(monkeypatch):
    med = _med(
        start_date=datetime.now(timezone.utc) - timedelta(days=2),
        end_date=datetime.now(timezone.utc) + timedelta(days=5),
    )
    db = _DB(med)
    user = _patient_user(monkeypatch)

    assert patient_medications.take_medication(
        med_id=22, slot=None, current_user=user, db=db, clinic_id=4
    ).status == "taken"


def test_a_doctor_may_still_activate_an_unschedulable_drug_by_saying_so():
    """Reconciliation is also a safety act, so the door cannot simply be shut.

    Only an active row reaches `known_medications`, which the next plan's
    drug-interaction reasoning reads. Refusing outright would hide a drug the
    patient really takes from interaction checking because nobody had typed its
    clock times — worse than the inert row the guard exists to prevent.
    """
    med = _med(drug_name="Metformin", frequency="twice daily")

    patient_medications._assert_schedulable(
        [med], acknowledged=True, doctor_id=7
    )  # does not raise
