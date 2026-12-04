"""A disclosure grant now opens a door, and only the door it names.

v7 §18/§76: cross-hospital access is "minimum-necessary, RBAC/ABAC governed,
consent/legal-basis aware and audited".

`disclosure_grants` recorded authority to release named categories of one
patient's record. **Nothing ever served data under one.** The permits existed
and no door opened with them, which is worse than having no permits: it suggests
a control that is not actually there.

The failure modes this path must not have:

  a grant used by the wrong organisation  -> a grant becomes a bearer token,
                                             usable by whoever holds its id

  a scope the grant does not cover        -> minimum-necessary is a slogan

  an unpermitted scope returning []       -> reads as "this patient has no
                                             labs", which is a different and
                                             dangerous clinical statement

  a read that leaves no trace             -> §76 requires the USE to be
                                             audited, not merely the authority
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_disclosure_read.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.exchange_governance import (
    BASIS_CONSENT,
    DISCLOSURE_GRANTED,
    SCOPE_ALLERGIES,
    SCOPE_DIAGNOSES,
    SCOPE_LABS,
    SCOPE_MEDICATIONS,
    DisclosureAccessLog,
    DisclosureGrant,
    OrganizationTrust,
)
from app.services import exchange_governance as gov
from app.services.disclosure_read import (
    SUPPORTED_SCOPES,
    UnsupportedScope,
    read_scope,
)

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)
TEST_TABLES = [
    OrganizationTrust.__table__,
    DisclosureGrant.__table__,
    DisclosureAccessLog.__table__,
]

DISCLOSING = 1
RECEIVING = 2
STRANGER = 3
PATIENT = 500
DOCTOR = 20
ADMIN = 10
CONSENT_ID = 900


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


def _granted(db, *, scopes=(SCOPE_MEDICATIONS,), trust_scopes=None):
    gov.establish_trust(
        db,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=RECEIVING,
        permitted_scopes=list(trust_scopes if trust_scopes is not None else scopes),
        established_by_user_id=ADMIN,
    )
    req = gov.request_disclosure(
        db,
        patient_id=PATIENT,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=RECEIVING,
        requesting_user_id=DOCTOR,
        legal_basis=BASIS_CONSENT,
        requested_scopes=list(scopes),
        purpose="continuity of rehabilitation care after transfer",
        consent_record_id=CONSENT_ID,
    )
    return gov.grant(db, disclosure=req, granted_scopes=list(scopes), decided_by_user_id=ADMIN)


def _authorise(db, *, scope, receiving=RECEIVING):
    """Exactly the authorisation the endpoint performs."""
    return gov.assert_may_disclose(
        db,
        patient_id=PATIENT,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=receiving,
        scope=scope,
        user_id=DOCTOR,
    )


# --------------------------------------------------------------------------
# Minimum-necessary: the grant opens one door, not the building
# --------------------------------------------------------------------------


def test_the_granted_scope_is_authorised(db):
    _granted(db, scopes=(SCOPE_MEDICATIONS,))
    assert _authorise(db, scope=SCOPE_MEDICATIONS).id is not None


def test_a_scope_the_grant_does_not_cover_is_refused(db):
    """Refused -- NOT returned empty.

    An empty list reads as 'this patient has no labs'. That is a different
    clinical statement from 'you may not see this patient's labs', and a
    receiving clinician cannot tell them apart.
    """
    _granted(db, scopes=(SCOPE_MEDICATIONS,), trust_scopes=(SCOPE_MEDICATIONS, SCOPE_LABS))
    with pytest.raises(gov.ExchangeDenied) as exc:
        _authorise(db, scope=SCOPE_LABS)
    assert "minimum-necessary" in exc.value.reason


def test_a_grant_is_not_a_bearer_token(db):
    """Another organisation holding the grant id must not be able to use it."""
    _granted(db)
    with pytest.raises(gov.ExchangeDenied):
        _authorise(db, scope=SCOPE_MEDICATIONS, receiving=STRANGER)


def test_a_revoked_grant_stops_opening_the_door(db):
    g = _granted(db)
    gov.revoke(db, disclosure=g, reason="patient withdrew consent")
    with pytest.raises(gov.ExchangeDenied):
        _authorise(db, scope=SCOPE_MEDICATIONS)


def test_an_expired_grant_stops_opening_the_door(db):
    gov.establish_trust(
        db,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=RECEIVING,
        permitted_scopes=[SCOPE_MEDICATIONS],
        established_by_user_id=ADMIN,
    )
    req = gov.request_disclosure(
        db,
        patient_id=PATIENT,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=RECEIVING,
        requesting_user_id=DOCTOR,
        legal_basis=BASIS_CONSENT,
        requested_scopes=[SCOPE_MEDICATIONS],
        purpose="continuity of care",
        consent_record_id=CONSENT_ID,
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    gov.grant(db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN)
    with pytest.raises(gov.ExchangeDenied) as exc:
        _authorise(db, scope=SCOPE_MEDICATIONS)
    assert "expired" in exc.value.reason


# --------------------------------------------------------------------------
# The read itself is recorded
# --------------------------------------------------------------------------


def test_exercising_the_grant_writes_an_access_record(db):
    """§76 audits USE. A grant never used and one used repeatedly must differ."""
    g = _granted(db)
    authorised = _authorise(db, scope=SCOPE_MEDICATIONS)
    gov.record_access(
        db, disclosure=authorised, scope=SCOPE_MEDICATIONS, user_id=DOCTOR, record_count=3
    )
    db.flush()

    history = gov.access_history(db, patient_id=PATIENT)
    assert len(history) == 1
    entry = history[0]
    assert entry["grant_id"] == g.id
    assert entry["scope"] == SCOPE_MEDICATIONS
    assert entry["legal_basis"] == BASIS_CONSENT
    assert entry["record_count"] == 3
    assert entry["accessed_by_user_id"] == DOCTOR


def test_an_unexercised_grant_leaves_no_access_record(db):
    _granted(db)
    _authorise(db, scope=SCOPE_MEDICATIONS)
    assert gov.access_history(db, patient_id=PATIENT) == []


def test_the_authorisation_returns_the_grant_the_access_is_recorded_against(db):
    """Authorisation and audit cannot drift apart if the check hands back the
    grant the caller must log against."""
    g = _granted(db)
    authorised = _authorise(db, scope=SCOPE_MEDICATIONS)
    assert authorised.id == g.id
    assert authorised.status == DISCLOSURE_GRANTED


# --------------------------------------------------------------------------
# Reading a category
# --------------------------------------------------------------------------


def test_every_scope_the_governance_layer_grants_has_a_reader():
    """A grant for a category nothing can read is authority that does nothing.

    Not every exchange scope is implemented -- imaging, procedures and
    documents are not -- so this asserts the READERS cover the scopes actually
    used, and that the gap is explicit rather than silent.
    """
    assert SCOPE_DIAGNOSES in SUPPORTED_SCOPES
    assert SCOPE_MEDICATIONS in SUPPORTED_SCOPES
    assert SCOPE_ALLERGIES in SUPPORTED_SCOPES
    assert SCOPE_LABS in SUPPORTED_SCOPES


def test_an_unimplemented_scope_is_refused_not_approximated(db):
    """'imaging' is a real exchange scope with no reader. Returning [] would
    assert the patient has no imaging, which nobody verified."""
    with pytest.raises(UnsupportedScope) as exc:
        read_scope(db, patient_id=PATIENT, scope="imaging")
    assert "imaging" in str(exc.value)


def test_the_endpoint_performs_the_steps_in_the_order_that_fails_closed():
    """The read must not happen before authorisation, and the audit must not
    happen before the read."""
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "api"
        / "endpoints"
        / "exchange_api.py"
    ).read_text(encoding="utf-8")

    body = src[src.index("def read_disclosed_record(") :]
    # Anchor on the CALL sites, not the names. The function's docstring
    # describes the same steps in the same order, so a bare name search finds
    # the prose first -- which is how the first version of this test failed
    # against correct code.
    i_owner = body.index("grant.receiving_clinic_id != clinic_id")
    i_authz = body.index("service.assert_may_disclose(")
    i_read = body.index("read_scope(ro,")
    i_audit = body.index("service.record_access(")

    assert i_owner < i_authz < i_read < i_audit, (
        "steps must run: ownership -> authorisation -> read -> audit"
    )


def test_the_gap_between_what_may_be_granted_and_what_can_be_read_is_explicit():
    """Nine scopes may be GRANTED; six can actually be READ.

    That gap is real and deliberate -- imaging, procedures and documents are
    stored as artefacts this module does not serve. What is dangerous is the gap
    being INVISIBLE: an administrator can grant `imaging` today, believe access
    was conferred, and only discover at the point of care that the request 400s.

    Pinning both sides means adding a scope to EXCHANGE_SCOPES without a reader
    fails here, with a message naming the scope, rather than in a handover.

    The subset assertion matters in the other direction too: a reader for a
    scope the exchange cannot grant is unreachable code that looks like a
    feature.
    """
    from app.models.exchange_governance import EXCHANGE_SCOPES

    assert SUPPORTED_SCOPES <= EXCHANGE_SCOPES, (
        f"readers exist for scopes the exchange never grants: "
        f"{sorted(SUPPORTED_SCOPES - EXCHANGE_SCOPES)}"
    )

    unreadable = EXCHANGE_SCOPES - SUPPORTED_SCOPES
    assert unreadable == {"imaging", "procedures", "documents"}, (
        f"the set of grantable-but-unreadable scopes changed to {sorted(unreadable)}. "
        "If a scope was added to the exchange, give it a reader in disclosure_read "
        "or record here, deliberately, that it cannot be served."
    )


def test_which_authority_was_used_is_not_left_to_the_query_plan(db):
    """Two grants can cover the same scope. WHICH one authorised the read is
    recorded in the access log, so it must be decided, not observed.

    The candidate query had no ORDER BY, so the grant returned first -- and
    therefore the grant id written into the audit trail -- was whatever the
    database happened to yield. Two hospitals reconciling an audit would find
    the read attributed to an authority nobody chose, and revoking "the grant
    that was used" could revoke the wrong one.

    The operative authority is the most recent decision, with the id as a
    tiebreak so two decisions in the same instant still resolve the same way
    every time.
    """
    gov.establish_trust(
        db,
        disclosing_clinic_id=DISCLOSING,
        receiving_clinic_id=RECEIVING,
        permitted_scopes=[SCOPE_MEDICATIONS],
        established_by_user_id=ADMIN,
    )

    def _grant_decided_at(when):
        req = gov.request_disclosure(
            db,
            patient_id=PATIENT,
            disclosing_clinic_id=DISCLOSING,
            receiving_clinic_id=RECEIVING,
            requesting_user_id=DOCTOR,
            legal_basis=BASIS_CONSENT,
            requested_scopes=[SCOPE_MEDICATIONS],
            purpose="continuity of rehabilitation care",
            consent_record_id=CONSENT_ID,
        )
        g = gov.grant(
            db, disclosure=req, granted_scopes=[SCOPE_MEDICATIONS], decided_by_user_id=ADMIN
        )
        g.decided_at = when
        db.flush()
        return g

    # Inserted oldest-decision FIRST, so "whatever the DB yields first" and
    # "the most recent decision" are different rows.
    older = _grant_decided_at(datetime(2026, 1, 1, tzinfo=timezone.utc))
    newer = _grant_decided_at(datetime(2026, 6, 1, tzinfo=timezone.utc))
    assert older.id < newer.id

    chosen = _authorise(db, scope=SCOPE_MEDICATIONS)
    assert chosen.id == newer.id, (
        "the operative grant must be the most recent decision, not the row the "
        "database returned first"
    )
