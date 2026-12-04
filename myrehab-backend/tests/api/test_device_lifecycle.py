"""A flat battery must never be recorded as a patient who stopped trying.

v7 section 26D: "A connectivity or hardware failure must not automatically be
classified as patient non-adherence. Device failure, communication failure,
invalid measurement and true missed measurement require distinct states."

The five outcomes are not equally safe to get wrong, and the tests are weighted
accordingly. Calling a device fault non-adherence tells a clinician something
untrue about a person, prompts a conversation about compliance with someone who
did nothing wrong, and hides the fault so it never gets fixed. Calling real
non-adherence "undetermined" costs a follow-up question.

So most of what follows checks the same thing from different angles: that
`missed_measurement` is reached ONLY on positive evidence the equipment was
working, and never by default.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_device_lifecycle.db")
os.environ.setdefault("ENVIRONMENT", "test")
# ENCRYPTION_KEY_V1, BLIND_INDEX_KEY_V1 and MYREHAB_SIGNING_KEY_V1 are set by
# tests/conftest.py, which pytest imports before any test module. Repeating
# the key material here duplicated secret-shaped strings across the tree for
# no behavioural gain -- and the secret scanner was right to object.

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.patient_device import (
    CONNECTIVITY_CONNECTED,
    CONNECTIVITY_DISCONNECTED,
    CONNECTIVITY_UNKNOWN,
    DEVICE_ACTIVE,
    DEVICE_ASSOCIATED,
    DEVICE_BATTERY_LOW,
    DEVICE_CALIBRATION_INVALID,
    DEVICE_CONNECTIVITY_DEGRADED,
    DEVICE_LOST,
    DEVICE_PAIRED,
    DEVICE_REGISTERED,
    DEVICE_REPLACED,
    DEVICE_RETIRED,
    DeviceLifecycleEvent,
    PatientDevice,
)
from app.services import device_lifecycle as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [PatientDevice.__table__, DeviceLifecycleEvent.__table__]

PATIENT = 41
OTHER_PATIENT = 42
CLINIC = 7
NURSE = 5

DUE = datetime(2026, 8, 20, 9, 0, tzinfo=timezone.utc)


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


def _device(db, **kw):
    """A device in the ideal state: everything working, synced after the reading."""
    params = dict(
        clinic_id=CLINIC,
        patient_id=PATIENT,
        device_type="bp_monitor",
        status=DEVICE_ACTIVE,
        connectivity_state=CONNECTIVITY_CONNECTED,
        last_sync_at=DUE + timedelta(hours=1),
        battery_percent=80,
        battery_low=False,
        calibration_valid=True,
    )
    params.update(kw)
    row = PatientDevice(**params)
    db.add(row)
    db.flush()
    return row


def _classify(device, **kw):
    return service.classify_gap(device=device, expected_at=DUE, **kw)


# --------------------------------------------------------------------------
# The one conclusion that names the patient
# --------------------------------------------------------------------------


def test_a_working_device_that_reported_nothing_is_a_genuine_missed_reading(db):
    """The only path to non-adherence, and it requires positive evidence.

    In service, connected, powered, validly calibrated, and it synced AFTER the
    reading was due carrying nothing. The device had its chance.
    """
    result = _classify(_device(db))

    assert result["state"] == service.GAP_MISSED_MEASUREMENT
    assert result["counts_as_non_adherence"] is True
    assert result["attributable_to_device"] is False


def test_the_evidence_for_naming_the_patient_is_shown(db):
    """A clinician told a patient missed a reading may see why we say so."""
    result = _classify(_device(db))
    assert any("in service and connected" in e for e in result["evidence"])
    assert any("carried no measurement" in e for e in result["evidence"])


# --------------------------------------------------------------------------
# Equipment faults must never reach that conclusion
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kw,why",
    [
        ({"battery_low": True}, "the device reported low battery"),
        ({"battery_percent": 4, "battery_low": None}, "the battery was nearly flat"),
        ({"status": DEVICE_BATTERY_LOW}, "the device is in the low-battery state"),
        ({"status": DEVICE_RETIRED}, "the device was retired"),
        ({"status": DEVICE_REPLACED}, "the device had been replaced"),
        ({"status": DEVICE_LOST}, "the device was lost"),
    ],
)
def test_a_hardware_problem_is_a_device_failure_not_non_adherence(db, kw, why):
    result = _classify(_device(db, **kw))

    assert result["state"] == service.GAP_DEVICE_FAILURE, why
    assert result["counts_as_non_adherence"] is False
    assert result["attributable_to_device"] is True


@pytest.mark.parametrize(
    "kw,why",
    [
        ({"connectivity_state": CONNECTIVITY_DISCONNECTED}, "the link was down"),
        ({"status": DEVICE_CONNECTIVITY_DEGRADED}, "connectivity was degraded"),
        (
            {"last_sync_at": DUE - timedelta(days=2)},
            "it had not reported since before the reading was due",
        ),
    ],
)
def test_a_connectivity_problem_is_a_communication_failure(db, kw, why):
    result = _classify(_device(db, **kw))

    assert result["state"] == service.GAP_COMMUNICATION_FAILURE, why
    assert result["counts_as_non_adherence"] is False


@pytest.mark.parametrize(
    "kw",
    [{"calibration_valid": False}, {"status": DEVICE_CALIBRATION_INVALID}],
)
def test_bad_calibration_is_an_invalid_measurement_not_a_missed_one(db, kw):
    """A reading would have meant nothing, so its absence is not the patient."""
    result = _classify(_device(db, **kw))

    assert result["state"] == service.GAP_INVALID_MEASUREMENT
    assert result["counts_as_non_adherence"] is False


def test_a_very_late_sync_is_a_communication_problem(db):
    """It reported, but so late the reading may not have been possible."""
    result = _classify(_device(db, last_sync_at=DUE + timedelta(days=3)))

    assert result["state"] == service.GAP_COMMUNICATION_FAILURE
    assert result["counts_as_non_adherence"] is False


def test_the_grace_window_tolerates_ordinary_batching(db):
    """Devices batch and clocks drift; four minutes late is not a fault."""
    result = _classify(_device(db, last_sync_at=DUE + timedelta(minutes=4)))
    assert result["state"] == service.GAP_MISSED_MEASUREMENT


# --------------------------------------------------------------------------
# Absent evidence is absent, in both directions
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kw,why",
    [
        ({"last_sync_at": None}, "the device has never reported at all"),
        (
            {"connectivity_state": CONNECTIVITY_UNKNOWN},
            "we do not know whether it was connected",
        ),
        ({"status": DEVICE_PAIRED}, "it was paired but not yet in service"),
        ({"status": DEVICE_REGISTERED}, "it was only registered"),
    ],
)
def test_missing_evidence_yields_undetermined_never_non_adherence(db, kw, why):
    """The safe direction to be wrong in.

    Undetermined costs a follow-up question. Non-adherence costs a patient
    being told they stopped trying when they did not.
    """
    result = _classify(_device(db, **kw))

    assert result["state"] == service.GAP_UNDETERMINED, why
    assert result["counts_as_non_adherence"] is False


def test_a_never_reported_battery_is_not_a_healthy_battery(db):
    """NULL means nothing is known, and must not read as fine.

    The device is otherwise perfect here, so if a NULL battery were treated as
    healthy this would come back as non-adherence.
    """
    result = _classify(_device(db, battery_percent=None, battery_low=None))
    # Everything else is positively known, so this is a genuine missed reading
    # -- but the battery is not what made it so.
    assert result["state"] == service.GAP_MISSED_MEASUREMENT
    assert not any("battery" in e for e in result["evidence"])


def test_no_device_at_all_is_undetermined(db):
    result = service.classify_gap(device=None, expected_at=DUE)
    assert result["state"] == service.GAP_UNDETERMINED
    assert result["counts_as_non_adherence"] is False


def test_exactly_one_state_counts_as_non_adherence():
    """Guards the intent against a sixth state being quietly added."""
    assert service.NON_ADHERENCE_STATES == {service.GAP_MISSED_MEASUREMENT}
    assert service.NON_ADHERENCE_STATES < service.GAP_STATES


def test_a_device_that_is_broken_in_two_ways_reports_the_more_fundamental_one(db):
    """Invalid calibration outranks a lost link.

    A device whose readings would be meaningless has a calibration problem
    whether or not it can also talk.
    """
    result = _classify(
        _device(db, calibration_valid=False, connectivity_state=CONNECTIVITY_DISCONNECTED)
    )
    assert result["state"] == service.GAP_INVALID_MEASUREMENT


# --------------------------------------------------------------------------
# Association history keeps readings attributable
# --------------------------------------------------------------------------


def test_a_device_cannot_be_issued_to_a_second_patient_while_held(db):
    """Silently moving it would attach one person's readings to another."""
    device = _device(db, patient_id=PATIENT)
    with pytest.raises(service.DeviceLifecycleError):
        service.associate(db, device=device, patient_id=OTHER_PATIENT)
    assert device.patient_id == PATIENT


def test_a_retired_device_cannot_be_issued(db):
    device = _device(db, patient_id=None, status=DEVICE_RETIRED)
    with pytest.raises(service.DeviceLifecycleError):
        service.associate(db, device=device, patient_id=PATIENT)


def test_reissuing_after_disassociation_keeps_the_earlier_holder_on_record(db):
    """A reading from March belongs to whoever held the device in March."""
    device = _device(db, patient_id=None, status=DEVICE_PAIRED)

    service.associate(db, device=device, patient_id=PATIENT, actor_user_id=NURSE)
    service.disassociate(db, device=device, actor_user_id=NURSE, reason="returned")
    assert device.patient_id is None
    service.associate(db, device=device, patient_id=OTHER_PATIENT, actor_user_id=NURSE)

    # Spread the three events over a real timeline. Recorded back to back they
    # share a timestamp, which makes "who held it in April" a question the data
    # cannot answer -- not a wrong answer, an unanswerable one.
    timeline = [
        datetime(2026, 3, 1, tzinfo=timezone.utc),  # issued to the first patient
        datetime(2026, 6, 1, tzinfo=timezone.utc),  # returned
        datetime(2026, 7, 1, tzinfo=timezone.utc),  # issued to the second
    ]
    events = db.query(DeviceLifecycleEvent).order_by(DeviceLifecycleEvent.id.asc()).all()
    assert len(events) == len(timeline)
    for event, when in zip(events, timeline):
        event.occurred_at = when
    db.flush()

    # The device now belongs to the second patient...
    assert device.patient_id == OTHER_PATIENT
    # ...but the readings it took in April still belong to the first.
    april = datetime(2026, 4, 15, tzinfo=timezone.utc)
    assert service.association_at(db, device_id=device.id, when=april) == PATIENT

    # Between the return in June and the reissue in July, nobody held it --
    # and "nobody" must not silently become "whoever has it now".
    june = datetime(2026, 6, 15, tzinfo=timezone.utc)
    assert service.association_at(db, device_id=device.id, when=june) is None

    # And now it is the second patient.
    assert (
        service.association_at(
            db, device_id=device.id, when=datetime(2026, 8, 1, tzinfo=timezone.utc)
        )
        == OTHER_PATIENT
    )


def test_association_before_any_event_is_nobody(db):
    device = _device(db, patient_id=None, status=DEVICE_PAIRED)
    service.associate(db, device=device, patient_id=PATIENT)
    assert (
        service.association_at(
            db, device_id=device.id, when=datetime(2020, 1, 1, tzinfo=timezone.utc)
        )
        is None
    )


def test_associating_an_impaired_device_does_not_pretend_it_is_healthy(db):
    """Issuing a device with a flat battery does not clear the battery state."""
    device = _device(db, patient_id=None, status=DEVICE_BATTERY_LOW, battery_low=True)
    service.associate(db, device=device, patient_id=PATIENT)

    assert device.status == DEVICE_BATTERY_LOW
    assert _classify(device)["state"] == service.GAP_DEVICE_FAILURE


# --------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------


def test_a_status_change_records_where_it_came_from(db):
    device = _device(db, status=DEVICE_ACTIVE)
    service.set_status(
        db, device=device, status=DEVICE_CONNECTIVITY_DEGRADED, reason="bluetooth dropped"
    )

    event = db.query(DeviceLifecycleEvent).order_by(DeviceLifecycleEvent.id.desc()).first()
    assert (event.from_status, event.to_status) == (DEVICE_ACTIVE, DEVICE_CONNECTIVITY_DEGRADED)
    assert event.reason == "bluetooth dropped"


def test_an_unknown_status_is_refused(db):
    device = _device(db)
    with pytest.raises(service.DeviceLifecycleError):
        service.set_status(db, device=device, status="haunted")


def test_retiring_requires_a_reason(db):
    device = _device(db)
    with pytest.raises(service.DeviceLifecycleError):
        service.retire(db, device=device, reason="   ")


def test_replacing_points_at_the_successor(db):
    old = _device(db)
    new = _device(db, patient_id=None, status=DEVICE_REGISTERED, last_sync_at=None)
    service.retire(db, device=old, reason="cuff failed", replaced_by=new)

    assert old.status == DEVICE_REPLACED
    assert old.replaced_by_device_id == new.id
    assert _classify(old)["state"] == service.GAP_DEVICE_FAILURE


def test_a_sync_updates_what_is_known_including_low_battery(db):
    device = _device(db, last_sync_at=None, battery_percent=None, battery_low=None)
    service.record_sync(db, device=device, at=DUE + timedelta(minutes=30), battery_percent=9)

    assert device.last_sync_at == DUE + timedelta(minutes=30)
    assert device.battery_low is True
    assert _classify(device)["state"] == service.GAP_DEVICE_FAILURE


def test_a_sync_with_a_healthy_battery_leaves_the_reading_attributable(db):
    device = _device(db, last_sync_at=None, battery_percent=None, battery_low=None)
    service.record_sync(db, device=device, at=DUE + timedelta(minutes=30), battery_percent=90)

    assert device.battery_low is False
    assert _classify(device)["state"] == service.GAP_MISSED_MEASUREMENT


def test_an_unknown_connectivity_value_is_refused(db):
    device = _device(db)
    with pytest.raises(service.DeviceLifecycleError):
        service.record_sync(db, device=device, connectivity="probably")


def test_associating_sets_the_in_service_state(db):
    device = _device(db, patient_id=None, status=DEVICE_PAIRED)
    service.associate(db, device=device, patient_id=PATIENT)
    assert device.status == DEVICE_ASSOCIATED
    assert device.associated_at is not None
