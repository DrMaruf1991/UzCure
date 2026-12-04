"""MyHub content is anchored to the doctor's verified specialty profile.

Changed 2026-09-17 (backend-o4-myhub-specialty-scoping): these tests used
doctor_education_extra._doctor_specialty_terms/_matches_specialty, a raw lower-case
string comparison used by two of the six MyHub reads. An LLM-written "Pain medicine"
never matched the stored key "pain_medicine", and the other reads did not filter at
all. The rule now lives in app/services/myhub_scope.py for every section; the same
three guarantees are pinned against it.
"""

from types import SimpleNamespace

from app.services.myhub_scope import specialty_scope


def test_specialty_terms_are_anchored_to_verified_profile():
    doctor = SimpleNamespace(
        specialty="Cardiology",
        subspecialties=["Electrophysiology"],
        specialty_status="verified",
    )

    assert {"cardiology", "electrophysiology"} <= specialty_scope(doctor).terms


def test_unverified_profile_cannot_receive_specialty_feed():
    doctor = SimpleNamespace(specialty="Cardiology", subspecialties=[], specialty_status="pending")

    assert specialty_scope(doctor) is None


def test_content_must_match_authoritative_specialty_terms():
    scope = specialty_scope(
        SimpleNamespace(
            specialty="cardiology",
            subspecialties=["electrophysiology"],
            specialty_status="verified",
        )
    )

    assert scope.matches(["cardiology"])
    assert scope.matches("electrophysiology")
    assert not scope.matches(["neurology"])
    assert not scope.matches(None)
