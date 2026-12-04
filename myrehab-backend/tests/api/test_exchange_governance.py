"""Cross-hospital access fails closed, at every step, for a stated reason.

v7 §18: "Do not implement unrestricted cross-hospital database access." A doctor
at Hospital B may read Hospital A's record "ONLY WHEN both organizations are
integrated into UzCure and the requesting clinician has a valid care
relationship and authorization/legal basis."

The ways this could go wrong, each with a test:

  no trust relationship, but a grant  -> a per-patient grant between two
                                         organisations that never agreed to
                                         exchange is authority nobody had
                                         standing to give

  grant covers more than was asked    -> minimum-necessary becomes a slogan

  a grant that outlives its purpose   -> access persists after the reason for
                                         it ended

  consent claimed with none on file   -> the record says "consented" and the
                                         patient never consented

  break-glass indistinguishable from  -> emergency access disappears into the
  ordinary access                        normal audit trail and nobody reviews it

  trust read as mutual                -> agreeing to disclose becomes agreeing
                                         to receive, granting a direction
                                         nobody agreed to
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_exchange_governance.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.exchange_governance import (
    BASIS_BREAK_GLASS,
    BASIS_CONSENT,
    BASIS_VITAL_INTEREST,
    DISCLOSURE_EXPIRED,
    DISCLOSURE_GRANTED,
    DISCLOSURE_REVOKED,
    SCOPE_ALLERGIES,
    SCOPE_LABS,
    SCOPE_MEDICATIONS,
    TRUST_SUSPENDED,
    DisclosureAccessLog,
    DisclosureGrant,
    OrganizationTrust,
)
from app.services import exchange_governance as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    OrganizationTrust.__table__,
    DisclosureGrant.__table__,
    DisclosureAccessLog.__table__,
]

HOSPITAL_A = 1  # discloses
HOSPITAL_B = 2  # receives
HOSPITAL_C = 3  # uninvolved
PATIENT = 500
DOCTOR_B = 20
ADMIN_A = 10
CONSENT_ID = 900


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


# `None` means "not specified"; an explicit [] must reach the service, or the
# empty-scope guards would be silently untested -- which is exactly what
# `scopes or [default]` did in the first version of these helpers.
_UNSET = object()


def _trust(db, *, scopes=_UNSET, disclosing=HOSPITAL_A, receiving=HOSPITAL_B):
    return service.establish_trust(
        db,
        disclosing_clinic_id=disclosing,
        receiving_clinic_id=receiving,
        permitted_scopes=([SCOPE_MEDICATIONS, SCOPE_ALLERGIES] if scopes is _UNSET else scopes),
        established_by_user_id=ADMIN_A,
        agreement_reference="MOU-2026-01",
    )


def _request(db, *, scopes=_UNSET, basis=BASIS_CONSENT, **kw):
    params = dict(
        patient_id=PATIENT,
        disclosing_clinic_id=HOSPITAL_A,
        receiving_clinic_id=HOSPITAL_B,
        requesting_user_id=DOCTOR_B,
        legal_basis=basis,
        requested_scopes=[SCOPE_MEDICATIONS] if scopes is _UNSET else scopes,
        purpose="continuity of rehabilitation care after transfer",
        consent_record_id=CONSENT_ID if basis == BASIS_CONSENT else None,
    )
    params.update(kw)
    return service.request_disclosure(db, **params)


def _granted(db, *, scopes=_UNSET, **kw):
    _trust(db)
    req = _request(db, scopes=scopes, **kw)
    return service.grant(
        db,
        disclosure=req,
        granted_scopes=[SCOPE_MEDICATIONS] if scopes is _UNSET else scopes,
        decided_by_user_id=ADMIN_A,
    )


def _assert_denied(db, **kw):
    params = dict(
        patient_id=PATIENT,
        disclosing_clinic_id=HOSPITAL_A,
        receiving_clinic_id=HOSPITAL_B,
        scope=SCOPE_MEDICATIONS,
        user_id=DOCTOR_B,
    )
    params.update(kw)
    with pytest.raises(service.ExchangeDenied) as exc:
        service.assert_may_disclose(db, **params)
    return exc.value


# --------------------------------------------------------------------------
# Trust is the widest gate
# --------------------------------------------------------------------------


def test_without_a_trust_relationship_nothing_can_be_disclosed(db):
    """A grant between organisations that never agreed to exchange is authority
    nobody had standing to give."""
    denied = _assert_denied(db)
    assert "trust relationship" in denied.reason


def test_a_disclosure_cannot_even_be_requested_without_trust(db):
    """Refused at request time too, so an unusable grant is never created."""
    with pytest.raises(service.ExchangeDenied):
        _request(db)


def test_trust_is_directed_and_does_not_work_in_reverse(db):
    """Agreeing to disclose is not agreeing to receive."""
    _trust(db, disclosing=HOSPITAL_A, receiving=HOSPITAL_B)

    assert (
        service.active_trust(db, disclosing_clinic_id=HOSPITAL_A, receiving_clinic_id=HOSPITAL_B)
        is not None
    )
    assert (
        service.active_trust(db, disclosing_clinic_id=HOSPITAL_B, receiving_clinic_id=HOSPITAL_A)
        is None
    ), "the reverse direction was never agreed"


def test_a_third_hospital_is_not_covered_by_someone_elses_agreement(db):
    _granted(db)
    denied = _assert_denied(db, receiving_clinic_id=HOSPITAL_C)
    assert "trust relationship" in denied.reason


def test_a_suspended_relationship_stops_disclosure(db):
    grant_row = _granted(db)
    trust = service.active_trust(
        db, disclosing_clinic_id=HOSPITAL_A, receiving_clinic_id=HOSPITAL_B
    )
    trust.status = TRUST_SUSPENDED
    db.flush()

    denied = _assert_denied(db)
    assert "trust relationship" in denied.reason
    assert grant_row.status == DISCLOSURE_GRANTED, "the grant is untouched; the relationship is not"


def test_an_expired_relationship_stops_disclosure(db):
    _granted(db)
    trust = service.active_trust(
        db, disclosing_clinic_id=HOSPITAL_A, receiving_clinic_id=HOSPITAL_B
    )
    trust.effective_to = datetime.now(timezone.utc) - timedelta(days=1)
    db.flush()
    _assert_denied(db)


def test_a_relationship_permitting_nothing_is_refused(db):
    with pytest.raises(service.ExchangeGovernanceError):
        _trust(db, scopes=[])


def test_an_organisation_cannot_trust_itself(db):
    with pytest.raises(service.ExchangeGovernanceError):
        _trust(db, disclosing=HOSPITAL_A, receiving=HOSPITAL_A)


# --------------------------------------------------------------------------
# Minimum-necessary
# --------------------------------------------------------------------------


def test_a_request_wider_than_the_agreement_is_refused_not_trimmed(db):
    """Silently narrowing would tell the requester they got what they asked for."""
    _trust(db, scopes=[SCOPE_MEDICATIONS])
    with pytest.raises(service.ExchangeDenied) as exc:
        _request(db, scopes=[SCOPE_MEDICATIONS, SCOPE_LABS])
    assert SCOPE_LABS in exc.value.reason


def test_a_grant_cannot_exceed_what_was_requested(db):
    _trust(db, scopes=[SCOPE_MEDICATIONS, SCOPE_ALLERGIES])
    req = _request(db, scopes=[SCOPE_MEDICATIONS])
    with pytest.raises(service.ExchangeGovernanceError):
        service.grant(
            db,
            disclosure=req,
            granted_scopes=[SCOPE_MEDICATIONS, SCOPE_ALLERGIES],
            decided_by_user_id=ADMIN_A,
        )


def test_granting_less_than_was_asked_is_the_normal_case(db):
    """A request for two categories answered with the one actually needed."""
    _trust(db, scopes=[SCOPE_MEDICATIONS, SCOPE_ALLERGIES])
    req = _request(db, scopes=[SCOPE_MEDICATIONS, SCOPE_ALLERGIES])
    service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )

    service.assert_may_disclose(
        db,
        patient_id=PATIENT,
        disclosing_clinic_id=HOSPITAL_A,
        receiving_clinic_id=HOSPITAL_B,
        scope=SCOPE_MEDICATIONS,
        user_id=DOCTOR_B,
    )
    denied = _assert_denied(db, scope=SCOPE_ALLERGIES)
    assert "minimum-necessary" in denied.reason


def test_a_grant_for_one_patient_does_not_cover_another(db):
    _granted(db)
    denied = _assert_denied(db, patient_id=PATIENT + 1)
    assert "no disclosure grant" in denied.reason


def test_a_disclosure_requesting_nothing_is_refused(db):
    _trust(db)
    with pytest.raises(service.ExchangeGovernanceError):
        _request(db, scopes=[])


def test_a_disclosure_without_a_purpose_is_refused(db):
    """Minimum-necessary cannot be judged against an unstated purpose."""
    _trust(db)
    with pytest.raises(service.ExchangeGovernanceError):
        _request(db, purpose="   ")


# --------------------------------------------------------------------------
# Legal basis
# --------------------------------------------------------------------------


def test_consent_based_disclosure_must_name_its_consent_record(db):
    """The one combination that must never exist: consented access with no
    consent on file."""
    _trust(db)
    with pytest.raises(service.ExchangeGovernanceError) as exc:
        _request(db, basis=BASIS_CONSENT, consent_record_id=None)
    assert "consent record" in str(exc.value)


def test_a_grant_claiming_consent_with_no_record_is_refused_at_use(db):
    """Checked at USE, not only at grant time: consent can be withdrawn after
    authority was given."""
    grant_row = _granted(db)
    grant_row.consent_record_id = None
    db.flush()

    denied = _assert_denied(db)
    assert "consent" in denied.reason


def test_a_non_consent_basis_does_not_require_a_consent_record(db):
    """Vital interest is a basis in its own right, not consent by another name."""
    _trust(db)
    req = _request(db, basis=BASIS_VITAL_INTEREST, consent_record_id=None)
    service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )
    assert (
        service.assert_may_disclose(
            db,
            patient_id=PATIENT,
            disclosing_clinic_id=HOSPITAL_A,
            receiving_clinic_id=HOSPITAL_B,
            scope=SCOPE_MEDICATIONS,
            user_id=DOCTOR_B,
        ).legal_basis
        == BASIS_VITAL_INTEREST
    )


def test_an_unknown_legal_basis_is_refused(db):
    _trust(db)
    with pytest.raises(service.ExchangeGovernanceError):
        _request(db, basis="because_i_asked_nicely")


# --------------------------------------------------------------------------
# Break-glass is a basis, not a bypass
# --------------------------------------------------------------------------


def test_emergency_access_must_justify_itself_at_the_moment_it_is_claimed(db):
    _trust(db)
    with pytest.raises(service.ExchangeGovernanceError) as exc:
        _request(db, basis=BASIS_BREAK_GLASS, break_glass_justification="  ")
    assert "justification" in str(exc.value)


def test_emergency_access_still_requires_a_trust_relationship(db):
    """v7 permits break-glass "only when legally and operationally supported".

    It is a legal basis travelling the same code path, not a flag that skips
    the checks -- so an organisation with no agreement cannot reach a record by
    declaring an emergency.
    """
    with pytest.raises(service.ExchangeDenied):
        _request(
            db,
            basis=BASIS_BREAK_GLASS,
            break_glass_justification="unconscious patient, unknown medications",
        )


def test_emergency_access_is_recorded_as_emergency(db):
    """It must not disappear into the ordinary audit trail."""
    _trust(db)
    req = _request(
        db,
        basis=BASIS_BREAK_GLASS,
        break_glass_justification="unconscious patient, unknown medications",
    )
    granted = service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )
    service.record_access(db, disclosure=granted, scope=SCOPE_MEDICATIONS, user_id=DOCTOR_B)

    history = service.access_history(db, patient_id=PATIENT)
    assert len(history) == 1
    assert history[0]["was_emergency_access"] is True
    assert history[0]["legal_basis"] == BASIS_BREAK_GLASS
    assert granted.break_glass_justification


# --------------------------------------------------------------------------
# Grants end
# --------------------------------------------------------------------------


def test_an_expired_grant_stops_working(db):
    """Access must not persist after the reason for it ended."""
    _trust(db)
    req = _request(db, expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
    service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )

    denied = _assert_denied(db)
    assert "expired" in denied.reason


def test_a_revoked_grant_stops_working(db):
    grant_row = _granted(db)
    service.revoke(db, disclosure=grant_row, reason="patient withdrew consent")

    denied = _assert_denied(db)
    assert grant_row.status == DISCLOSURE_REVOKED
    assert "no disclosure grant" in denied.reason


def test_revocation_must_say_why(db):
    grant_row = _granted(db)
    with pytest.raises(service.ExchangeGovernanceError):
        service.revoke(db, disclosure=grant_row, reason="")


def test_expiring_stale_grants_marks_them(db):
    _trust(db)
    req = _request(db, expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
    granted = service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )
    assert service.expire_stale_grants(db) == 1
    assert granted.status == DISCLOSURE_EXPIRED


def test_a_live_grant_is_not_expired_by_the_sweep(db):
    _trust(db)
    req = _request(db, expires_at=datetime.now(timezone.utc) + timedelta(days=30))
    granted = service.grant(
        db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN_A
    )
    assert service.expire_stale_grants(db) == 0
    assert granted.status == DISCLOSURE_GRANTED


def test_an_ungranted_request_authorises_nothing(db):
    """Asking is not being told yes."""
    _trust(db)
    _request(db)
    denied = _assert_denied(db)
    assert "no disclosure grant" in denied.reason


# --------------------------------------------------------------------------
# Audit records USE, not merely authority
# --------------------------------------------------------------------------


def test_access_is_logged_each_time_it_is_exercised(db):
    """A grant never used and one used two hundred times must not look alike."""
    granted = _granted(db)
    for _ in range(3):
        service.record_access(
            db, disclosure=granted, scope=SCOPE_MEDICATIONS, user_id=DOCTOR_B, record_count=7
        )

    history = service.access_history(db, patient_id=PATIENT)
    assert len(history) == 3
    assert {h["accessed_by_user_id"] for h in history} == {DOCTOR_B}
    assert {h["record_count"] for h in history} == {7}


def test_a_grant_that_was_never_used_has_no_access_history(db):
    _granted(db)
    assert service.access_history(db, patient_id=PATIENT) == []


def test_the_authorisation_check_returns_the_grant_the_access_is_logged_against(db):
    """Authorisation and audit cannot drift apart if the check hands back the
    grant the caller must record against."""
    granted = _granted(db)
    resolved = service.assert_may_disclose(
        db,
        patient_id=PATIENT,
        disclosing_clinic_id=HOSPITAL_A,
        receiving_clinic_id=HOSPITAL_B,
        scope=SCOPE_MEDICATIONS,
        user_id=DOCTOR_B,
    )
    assert resolved.id == granted.id

    logged = service.record_access(
        db, disclosure=resolved, scope=SCOPE_MEDICATIONS, user_id=DOCTOR_B
    )
    assert logged.grant_id == granted.id
    assert logged.legal_basis == granted.legal_basis


def test_an_unknown_scope_is_refused(db):
    _granted(db)
    denied = _assert_denied(db, scope="everything")
    assert "unknown exchange scope" in denied.reason


def test_every_denial_states_a_reason(db):
    """An access refusal a clinician cannot understand is one that gets worked
    around."""
    denied = _assert_denied(db)
    assert denied.reason and len(denied.reason) > 20
