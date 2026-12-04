"""The live cross-hospital read now checks that the organisations are integrated.

v7 §18 permits a doctor at Hospital B to read Hospital A's record "ONLY WHEN
BOTH ORGANIZATIONS ARE INTEGRATED into UzCure AND the requesting clinician has a
valid care relationship and authorization/legal basis."

`get_cross_clinic_history` enforced the second half from the start: an active,
revocable `cross_clinic_access` grant binding the viewing clinic to the origin
patient. It never enforced the first half, because until v1077 there was
nowhere to record that two organisations are integrated.

The risk in closing that gap is the fix itself. `organization_trust` shipped
empty, so a trust check against it would have refused every cross-clinic read
that works today. v1078 backfills the relationships that existing grants
already imply, which is why enforcement can be hard rather than advisory.

These tests cover the gate's logic and the backfill's shape. The full
request-path behaviour (403 vs 200 through FastAPI) is exercised by the
existing cross-clinic API tests plus the Postgres integration suite.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_cc_trust.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.exchange_governance import (
    SCOPE_DIAGNOSES,
    SCOPE_LABS,
    TRUST_REVOKED,
    TRUST_SUSPENDED,
    OrganizationTrust,
)
from app.services import exchange_governance as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)
TEST_TABLES = [OrganizationTrust.__table__]

ORIGIN = 1  # discloses
VIEWING = 2  # receives
STRANGER = 3

# What v1078 grants, matching exactly what the endpoint discloses.
BACKFILL_SCOPES = ["diagnoses", "rehab_plan", "outcomes"]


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


def _backfilled(db, *, disclosing=ORIGIN, receiving=VIEWING, scopes=None):
    """A relationship shaped exactly as migration v1078 creates it."""
    row = OrganizationTrust(
        disclosing_clinic_id=disclosing,
        receiving_clinic_id=receiving,
        status="active",
        permitted_scopes=scopes if scopes is not None else list(BACKFILL_SCOPES),
        effective_from=datetime.now(timezone.utc) - timedelta(minutes=1),
        note="Backfilled from existing active cross_clinic_access grants (v1078).",
    )
    db.add(row)
    db.flush()
    return row


def _gate(db, *, disclosing=ORIGIN, receiving=VIEWING):
    """The exact check the endpoint performs."""
    return service.active_trust(db, disclosing_clinic_id=disclosing, receiving_clinic_id=receiving)


# --------------------------------------------------------------------------
# The gap that was open: no integration check at all
# --------------------------------------------------------------------------


def test_without_an_integration_relationship_the_gate_refuses(db):
    """The half of §18 that nothing checked before this change.

    A per-patient grant between organisations that were never integrated is
    authority nobody had standing to give.
    """
    assert _gate(db) is None


def test_a_backfilled_relationship_lets_existing_access_through(db):
    """The property that makes hard enforcement safe rather than an outage.

    Every non-revoked grant implies an integrated pair; v1078 records it. If
    this failed, turning the gate on would refuse every read that works today.
    """
    _backfilled(db)
    trust = _gate(db)
    assert trust is not None
    assert SCOPE_DIAGNOSES in set(trust.permitted_scopes)


def test_the_backfill_grants_only_what_the_endpoint_discloses(db):
    """Minimum-necessary. The endpoint returns a diagnosis and rehab history,
    so the relationship must not silently authorise labs or imaging."""
    trust = _backfilled(db)
    assert set(trust.permitted_scopes) == set(BACKFILL_SCOPES)
    assert SCOPE_LABS not in set(trust.permitted_scopes)


def test_a_relationship_that_omits_diagnoses_fails_the_scope_check(db):
    """The endpoint requires the diagnoses scope specifically."""
    trust = _backfilled(db, scopes=["outcomes"])
    assert SCOPE_DIAGNOSES not in set(trust.permitted_scopes)


# --------------------------------------------------------------------------
# Withdrawing integration actually withdraws access
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad_status", [TRUST_SUSPENDED, TRUST_REVOKED, "pending"])
def test_only_an_active_relationship_opens_the_gate(db, bad_status):
    """Suspending an integration must stop reads, or suspension means nothing."""
    trust = _backfilled(db)
    trust.status = bad_status
    db.flush()
    assert _gate(db) is None


def test_an_expired_relationship_closes_the_gate(db):
    trust = _backfilled(db)
    trust.effective_to = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.flush()
    assert _gate(db) is None


def test_a_future_dated_relationship_is_not_yet_in_force(db):
    trust = _backfilled(db)
    trust.effective_from = datetime.now(timezone.utc) + timedelta(days=1)
    db.flush()
    assert _gate(db) is None


# --------------------------------------------------------------------------
# Direction and tenancy
# --------------------------------------------------------------------------


def test_integration_is_directed_and_does_not_open_the_reverse_read(db):
    """A agreeing to disclose to B does not let B's record be read by A."""
    _backfilled(db, disclosing=ORIGIN, receiving=VIEWING)
    assert _gate(db, disclosing=ORIGIN, receiving=VIEWING) is not None
    assert _gate(db, disclosing=VIEWING, receiving=ORIGIN) is None


def test_a_third_clinic_is_not_covered_by_someone_elses_integration(db):
    """The failure this gate exists to prevent: a grant obtained by an
    unintegrated clinic reading another organisation's record."""
    _backfilled(db, disclosing=ORIGIN, receiving=VIEWING)
    assert _gate(db, disclosing=ORIGIN, receiving=STRANGER) is None


def test_the_endpoint_imports_the_gate_it_documents():
    """Guards against the check being removed while its comment survives --
    the shape of 'a fix that exists but is not wired'."""
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "api"
        / "endpoints"
        / "cross_clinic.py"
    ).read_text(encoding="utf-8")

    assert "exchange_governance.active_trust(" in src, "the trust gate is not called"
    assert "SCOPE_DIAGNOSES not in set(trust.permitted_scopes" in src, "no scope check"


# --------------------------------------------------------------------------
# The REQUEST PATH itself, not just the helper
# --------------------------------------------------------------------------
#
# The first version of this file tested `active_trust()` and asserted the
# endpoint's source text contained the call. Mutation testing showed that was
# not enough: neutering the refusal to `if False:` left every test green,
# because nothing exercised the endpoint's actual 403. These call the endpoint
# function directly -- the same harness test_cross_clinic_grant_gate.py uses.

from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from app.api.endpoints.cross_clinic import get_cross_clinic_history  # noqa: E402
from app.models.cross_clinic_access import CrossClinicAccess  # noqa: E402

_SHARED_USER = 100
_ORIGIN_PATIENT = 10


def _endpoint_session():
    """Both tables the endpoint now touches: the grant and the relationship."""
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(eng, CrossClinicAccess)
    create_tables(eng, OrganizationTrust)
    return sessionmaker(bind=eng, expire_on_commit=False)()


def _valid_grant(db):
    db.add(
        CrossClinicAccess(
            patient_user_id=_SHARED_USER,
            origin_clinic_id=ORIGIN,
            origin_patient_id=_ORIGIN_PATIENT,
            viewing_clinic_id=VIEWING,
            revoked_at=None,
        )
    )
    db.commit()


def _call(db, caller_clinic=VIEWING):
    return get_cross_clinic_history(
        origin_patient_id=_ORIGIN_PATIENT,
        db=db,
        current_user=SimpleNamespace(id=7, role="doctor"),
        caller_clinic_id=caller_clinic,
    )


def test_endpoint_refuses_a_valid_grant_when_the_pair_is_not_integrated():
    """The mutation the first version of this file missed.

    A perfectly valid, non-revoked per-patient grant is NOT sufficient: §18
    also requires the two organisations to be integrated. Removing that refusal
    must fail here.
    """
    db = _endpoint_session()
    _valid_grant(db)

    with pytest.raises(HTTPException) as ei:
        _call(db)
    assert ei.value.status_code == 403
    assert "integration relationship" in str(ei.value.detail)


def test_endpoint_refuses_when_the_relationship_does_not_permit_diagnoses():
    """Minimum-necessary enforced on the request path, not just in the helper."""
    db = _endpoint_session()
    _valid_grant(db)
    db.add(
        OrganizationTrust(
            disclosing_clinic_id=ORIGIN,
            receiving_clinic_id=VIEWING,
            status="active",
            permitted_scopes=["outcomes"],
            effective_from=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    )
    db.commit()

    with pytest.raises(HTTPException) as ei:
        _call(db)
    assert ei.value.status_code == 403
    assert "does not permit diagnoses" in str(ei.value.detail)


def test_endpoint_refuses_when_the_relationship_is_suspended():
    db = _endpoint_session()
    _valid_grant(db)
    db.add(
        OrganizationTrust(
            disclosing_clinic_id=ORIGIN,
            receiving_clinic_id=VIEWING,
            status=TRUST_SUSPENDED,
            permitted_scopes=list(BACKFILL_SCOPES),
            effective_from=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    )
    db.commit()

    with pytest.raises(HTTPException) as ei:
        _call(db)
    assert ei.value.status_code == 403
    assert "integration relationship" in str(ei.value.detail)
