"""A critical alert for one patient must never suppress another patient's.

`_dedup_ref_key` read:

    f"{reference_type or ''}:{reference_id or ''}" or f"patient:{patient_id or ''}"

The first f-string is ALWAYS truthy -- with both halves empty it is still the
string ":" -- so the patient fallback was unreachable dead code and every event
carrying no reference collapsed to the single key ":".

`_is_duplicate` matches on (recipient user_id, event_type, ref_key). The patient
is NOT in that tuple. `patient_alert` is the platform's tier-1 clinical alert --
raised for a vitals breach, deterioration, a critical lab, a check-in safety
flag or a reported concern -- and none of its six emitters passes a reference.
It carries `dedup_minutes: 240`.

Result: one patient's critical alert suppressed EVERY other patient's critical
alert to the same doctor for four hours. A hypoglycaemia at 41 mg/dL is
discarded because a different patient had a high blood pressure earlier that
afternoon. On a doctor's panel of twenty patients, nineteen are silenced by the
first one to deteriorate.

Two different patients are never the same event.
"""

from __future__ import annotations

from app.services.notification_router import UnifiedNotificationRouter


class _Event:
    def __init__(self, patient_id=None, reference_type=None, reference_id=None,
                 dedup_ref_key=None):
        self.patient_id = patient_id
        self.reference_type = reference_type
        self.reference_id = reference_id
        self.dedup_ref_key = dedup_ref_key


def _key(**kw) -> str:
    return UnifiedNotificationRouter._dedup_ref_key(_Event(**kw))


def test_two_patients_with_no_reference_never_share_a_key():
    """The exact production shape: patient_alert passes no reference."""
    a = _key(patient_id=1)
    b = _key(patient_id=2)
    assert a != b, (
        "two different patients collapsed to the same dedup key; the second "
        "patient's critical alert would be discarded as a duplicate"
    )


def test_the_old_collapsed_key_is_gone():
    """Pin the actual defect, not a paraphrase of it."""
    assert _key(patient_id=1) != ":"
    assert _key() != ":"


def test_the_same_patient_still_deduplicates():
    """Suppression must keep working where it is correct."""
    assert _key(patient_id=7) == _key(patient_id=7)
    assert _key(patient_id=7, reference_type="vitals", reference_id=99) == _key(
        patient_id=7, reference_type="vitals", reference_id=99
    )


def test_the_same_reference_for_different_patients_is_not_a_duplicate():
    """Even a shared reference type must not cross the patient boundary."""
    assert _key(patient_id=1, reference_type="vitals", reference_id=5) != _key(
        patient_id=2, reference_type="vitals", reference_id=5
    )


def test_different_references_for_one_patient_stay_distinct():
    assert _key(patient_id=1, reference_type="vitals", reference_id=5) != _key(
        patient_id=1, reference_type="vitals", reference_id=6
    )


def test_an_explicit_key_still_wins():
    """Callers that compute their own identity are unaffected."""
    assert _key(patient_id=1, dedup_ref_key="explicit") == "explicit"


def test_events_with_no_patient_keep_one_grouping():
    """System and finance events carry no patient and must not fragment."""
    assert _key() == _key()
    assert _key(reference_type="invoice", reference_id=3) == _key(
        reference_type="invoice", reference_id=3
    )
