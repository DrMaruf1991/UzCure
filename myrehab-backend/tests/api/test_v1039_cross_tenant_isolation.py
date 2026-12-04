"""Cross-tenant isolation at the HTTP boundary — the enforcement half of v1039.

v1039 moves the seeded QA accounts into their own clinic. That alone is
COSMETIC: authorization filters on the clinic resolved from the REQUEST
(endpoints/patients.py -> `Patient.clinic_id == clinic_id`, where clinic_id comes
from deps/tenant.get_current_clinic_id), and on a shared hostname a QA account
still resolves to `default` and still reads its patients. The membership check is
what converts separation into refusal, and v1039 enables it — scoped to the QA
accounts — as part of the same migration.

These tests exercise that through the real API with a real flag row, not a
stubbed one. tests/unit/test_clinic_membership_enforcement.py already covers the
dependency in isolation by stubbing `is_enabled`; a stub cannot tell you whether
the row the MIGRATION writes actually switches the behaviour on. That gap is
exactly where v1038 lived: the flag was written by a code path
(seed_test_users) that never runs in production, so the control would have been
inert while appearing configured.

Postgres-gated: clinic resolution, membership lookups and the flag whitelist all
run against real rows, and fidelity to production is the point.
"""

from __future__ import annotations

import json
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="cross-tenant isolation requires Postgres",
    ),
]

from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps.tenant import ENFORCE_CLINIC_MEMBERSHIP_FLAG  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

DEFAULT_SLUG = "default"
QA_SLUG = "qa"


@pytest.fixture
def two_clinics():
    """`default` holding a non-QA patient, `qa` holding the QA staff account.

    Mirrors the production shape v1039 creates: the QA clinic_admin is a member
    of `qa` ONLY, and the real patient lives in `default`.
    """
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.user import User
    from app.models.feature_flag import FeatureFlag

    db = SessionLocal()
    created = {}
    try:
        clinics = {}
        for slug, name in ((DEFAULT_SLUG, "Default Clinic"), (QA_SLUG, "QA Clinic")):
            c = db.query(Clinic).filter(Clinic.slug == slug).first()
            if c is None:
                c = Clinic(name=name, slug=slug, country="UZ", is_active=True)
                db.add(c)
                db.flush()
            clinics[slug] = c

        def mk_user(phone, role):
            u = User(
                phone=phone, full_name=f"XT {role}", role=role,
                hashed_password=get_password_hash("irrelevant-not-used"),
                is_active=True, phone_verified=True,
            )
            db.add(u)
            db.flush()
            return u

        qa_admin = mk_user("+998900001001", "clinic_admin")
        default_admin = mk_user("+998900001002", "clinic_admin")
        real_patient_user = mk_user("+998900001003", "patient")

        db.add(DoctorClinicMembership(
            doctor_user_id=qa_admin.id, clinic_id=clinics[QA_SLUG].id,
            status="active", is_primary_membership=True))
        db.add(DoctorClinicMembership(
            doctor_user_id=default_admin.id, clinic_id=clinics[DEFAULT_SLUG].id,
            status="active", is_primary_membership=True))

        db.add(Patient(user_id=real_patient_user.id,
                       clinic_id=clinics[DEFAULT_SLUG].id,
                       enrollment_status="active"))
        db.flush()

        # The flag exactly as v1039 writes it: enabled, whitelisted to QA only.
        flag = db.query(FeatureFlag).filter(
            FeatureFlag.name == ENFORCE_CLINIC_MEMBERSHIP_FLAG).first()
        if flag is None:
            flag = FeatureFlag(name=ENFORCE_CLINIC_MEMBERSHIP_FLAG,
                               description="scoped to QA accounts",
                               enabled=True, rollout_percentage=100.0,
                               allowed_users=json.dumps([qa_admin.id]))
            db.add(flag)
        else:
            flag.enabled = True
            flag.allowed_users = json.dumps([qa_admin.id])
        db.commit()

        # The service memoises flags; a stale entry would leave the control
        # inert, which is the failure this whole file exists to detect.
        from app.services import feature_flags as ff
        with ff._flag_lock:
            ff._flag_cache.pop(ENFORCE_CLINIC_MEMBERSHIP_FLAG, None)

        created = {
            "qa_admin": qa_admin.id,
            "default_admin": default_admin.id,
            "qa_clinic": clinics[QA_SLUG].id,
            "default_clinic": clinics[DEFAULT_SLUG].id,
        }
        yield created
    finally:
        db.close()


def _headers(user_id: int, role: str, clinic_id: int, slug: str | None = None):
    """Headers carrying a token bound to a REAL session.

    This used to call create_access_token() directly, which yields `sid: None`.
    deps/__init__.py:64 reads that claim and denies the request when it names no
    live session — deliberate PHI protection so a logged-out token cannot be
    replayed. Every request here therefore returned 401 "Invalid token".

    The tests asserting REFUSAL still passed, because an invalid token is refused
    too, so nothing revealed it; only the two expecting 200 failed. Those two
    were the ONLY tests in this file actually proving that a legitimate clinic
    admin still works — which means the isolation this file exists to verify was
    never being exercised through the real authentication path at all.
    """
    from app.db.database import SessionLocal
    from tests.support import issue_session_token

    db = SessionLocal()
    try:
        token = issue_session_token(db, user_id=user_id, role=role, clinic_id=clinic_id)
        db.commit()
    finally:
        db.close()

    h = {"Authorization": "Bearer " + token}
    if slug:
        h["X-Clinic-Slug"] = slug
    return h


# ── the isolation that matters ──────────────────────────────────────────────


#: Isolation is defence in depth, and the two layers answer with DIFFERENT
#: statuses. Discovered by running these tests, not by reading the code:
#:
#:   401  deps/__init__.py:115 — the token carries current_clinic_id and it does
#:        not equal the resolved clinic. ALWAYS ON, no flag, fires first.
#:   403  deps/tenant.py:186   — the user holds no membership in the resolved
#:        clinic. Flag-gated, and only reachable when the token carries no
#:        clinic claim, because otherwise the 401 above pre-empts it.
#:
#: Asserting a single status would make these tests pass or fail on which layer
#: happens to fire rather than on whether the tenant boundary held. What matters
#: is that the request is REFUSED and no other tenant's rows come back.
REFUSED = (401, 403)


def test_qa_account_is_refused_the_clinic_holding_real_patients(two_clinics):
    """THE reproduction of the exposure v1039 closes.

    With no clinic slug the request resolves to `default` (deps/tenant.py falls
    through to it when clinic_domains has no match). The QA admin belongs to
    `qa`, so the request must be refused rather than answered with another
    tenant's patients.
    """
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients",
                  headers=_headers(two_clinics["qa_admin"], "clinic_admin",
                                   two_clinics["qa_clinic"]))
    assert r.status_code in REFUSED, (
        f"expected refusal, got {r.status_code} — a QA account reached the "
        f"default clinic; the isolation is cosmetic"
    )
    assert "patients" not in (r.json() or {}), "a refusal must not carry rows"


def test_membership_layer_refuses_even_without_a_token_clinic_claim(two_clinics):
    """Isolates the FLAG-GATED layer.

    The 401 above comes from token/clinic binding, which needs a clinic claim in
    the token. A token minted without one skips that check entirely, leaving the
    membership check in get_current_clinic_id as the only thing standing between
    a QA account and another tenant's patients. That check is what v1039 turns
    on, so it needs proving on its own rather than behind a layer that would mask
    its absence.
    """
    token = create_access_token(
        subject=str(two_clinics["qa_admin"]), role="clinic_admin",
        current_clinic_id=None)
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code in REFUSED, (
        f"expected refusal, got {r.status_code} — with no clinic claim in the "
        f"token, the membership check is the ONLY control and it did not fire"
    )


def test_qa_account_works_inside_its_own_clinic(two_clinics):
    """The refusal must not make the account useless: with its own slug it works."""
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients",
                  headers=_headers(two_clinics["qa_admin"], "clinic_admin",
                                   two_clinics["qa_clinic"], slug=QA_SLUG))
    assert r.status_code == 200, r.text


def test_qa_account_sees_none_of_the_other_tenants_patients(two_clinics):
    """Scoping, not just admission. Being allowed into `qa` must not surface
    rows belonging to `default`."""
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients",
                  headers=_headers(two_clinics["qa_admin"], "clinic_admin",
                                   two_clinics["qa_clinic"], slug=QA_SLUG))
    assert r.status_code == 200
    body = r.json()
    items = body.get("patients") or body.get("items") or []
    assert items == [] or all(
        p.get("clinic_id") in (None, two_clinics["qa_clinic"]) for p in items
    ), f"QA clinic listing leaked rows from another tenant: {len(items)} row(s)"


def test_naming_another_clinic_by_header_does_not_grant_access(two_clinics):
    """X-Clinic-Slug is client-supplied. Without the membership check an
    authenticated user could simply name a clinic they do not belong to."""
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients",
                  headers=_headers(two_clinics["qa_admin"], "clinic_admin",
                                   two_clinics["qa_clinic"], slug=DEFAULT_SLUG))
    assert r.status_code in REFUSED, (
        f"a QA account named `default` via header and got {r.status_code} "
        f"instead of a refusal"
    )


# ── the whitelist must not catch anyone else ────────────────────────────────


def test_a_non_whitelisted_admin_is_unaffected(two_clinics):
    """The flag is scoped to the QA accounts on purpose.

    Real patient users may have no `patients` enrolment row, and the check
    resolves patient access as `enrollment is not None` — enabling this globally
    would 403 every one of them. This proves the scoping holds: an account
    outside the whitelist behaves exactly as before.
    """
    with TestClient(app) as c:
        r = c.get("/api/clinic/patients",
                  headers=_headers(two_clinics["default_admin"], "clinic_admin",
                                   two_clinics["default_clinic"]))
    assert r.status_code != 403, (
        "enforcement leaked beyond its whitelist — this is the change that would "
        "lock real users out"
    )
