"""D-11 — DB-LEVEL cross-tenant isolation for nurse visits.

Complements tests/api/test_nurse_visit_access_scoping.py. Those tests assert the
SHAPE of the SQL clause `_visit_access_filter` returns; this one builds two real
clinics and executes the filter against the database, so it catches a regression
that produces a plausible-looking clause which nonetheless selects another
tenant's rows.

Why both are needed: the original defect was a `return sa.true()` fallthrough,
which the unit tests catch. But a future change could, say, scope clinic_admin
through the wrong join and still not be `sa.true()` — only executing it against
real rows proves isolation.

Reproduces the staging graph that closed the D-11 residual:

    clinic 1 -> patient A, patient B      clinic_admin A (member of clinic 1)
    clinic 2 -> patient C                 clinic_admin B (member of clinic 2)

Live probe this mirrors (staging, post-fix):
    clinic_admin A  LIST=[1, 2]  /3 -> 404
    clinic_admin B  LIST=[3]     /1 -> 404, /2 -> 404

Postgres-gated: the filter uses a scalar subquery over `patients`, and the point
is fidelity to production, so this is skipped on the SQLite fast suite.
"""

import os
from datetime import date

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="cross-tenant nurse-visit isolation requires Postgres",
    ),
]

from app.api.endpoints.nurse_visits import _visit_access_filter
from app.db.database import SessionLocal
from app.models.nurse_visit import NurseVisit

SLUG_1 = "d11_tenant_one"
SLUG_2 = "d11_tenant_two"


@pytest.fixture
def two_tenants():
    """Two clinics, three patients, three visits, two clinic admins."""
    from app.core.security import get_password_hash
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    made = {"clinics": [], "users": [], "patients": [], "visits": []}

    def clinic(slug, name):
        c = Clinic(name=name, slug=slug, country="UZ")
        db.add(c)
        db.flush()
        made["clinics"].append(c)
        return c

    def user(phone, role, name):
        u = User(phone=phone, hashed_password=get_password_hash("D11-Test-9aB!"), role=role)
        for attr, val in (("full_name", name), ("is_active", True)):
            if hasattr(u, attr):
                setattr(u, attr, val)
        db.add(u)
        db.flush()
        made["users"].append(u)
        return u

    def patient(u, c):
        p = Patient(user_id=u.id, clinic_id=c.id)
        db.add(p)
        db.flush()
        made["patients"].append(p)
        return p

    def visit(p, nurse_user, label):
        v = NurseVisit(
            patient_id=p.id,
            patient_name=label,
            patient_address="staging address",
            visit_type="patronage",
            scheduled_date=date.today(),
            scheduled_time="09:00",
            status="scheduled",
            priority="medium",
            assigned_nurse=label + " nurse",
            assigned_nurse_user_id=nurse_user.id,
        )
        db.add(v)
        db.flush()
        made["visits"].append(v)
        return v

    def member(u, c):
        db.add(
            DoctorClinicMembership(doctor_user_id=u.id, clinic_id=c.id, status="active")
        )
        db.flush()

    try:
        c1, c2 = clinic(SLUG_1, "D11 Tenant One"), clinic(SLUG_2, "D11 Tenant Two")

        n1 = user("+998950010001", "nurse", "D11 Nurse One")
        n2 = user("+998950010002", "nurse", "D11 Nurse Two")

        pa = patient(user("+998950010003", "patient", "D11 Patient A"), c1)
        pb = patient(user("+998950010004", "patient", "D11 Patient B"), c1)
        pc = patient(user("+998950010005", "patient", "D11 Patient C"), c2)

        va, vb, vc = visit(pa, n1, "A"), visit(pb, n1, "B"), visit(pc, n2, "C")

        ca_1 = user("+998950010006", "clinic_admin", "D11 Admin One")
        ca_2 = user("+998950010007", "clinic_admin", "D11 Admin Two")
        member(ca_1, c1)
        member(ca_2, c2)

        db.commit()
        yield {
            "db": db,
            "clinic1": c1, "clinic2": c2,
            "pa": pa, "pb": pb, "pc": pc,
            "va": va, "vb": vb, "vc": vc,
            "admin1": ca_1, "admin2": ca_2,
            "nurse1": n1, "nurse2": n2,
        }
    finally:
        # Cleanup is the harness's job: conftest's autouse _pg_truncate_between_tests
        # empties the Postgres tables between tests. Deleting here as well fought
        # that and tripped patients->clinics FK ordering.
        db.close()


def _visible_patient_ids(db, actor):
    rows = db.query(NurseVisit).filter(_visit_access_filter(db, actor)).all()
    return sorted({r.patient_id for r in rows})


def test_clinic_admin_sees_only_its_own_clinic(two_tenants):
    t = two_tenants
    got = _visible_patient_ids(t["db"], t["admin1"])
    assert t["pa"].id in got and t["pb"].id in got
    assert t["pc"].id not in got, "clinic_admin of clinic 1 must NOT see clinic 2's patient"


def test_clinic_admin_of_other_tenant_is_isolated(two_tenants):
    t = two_tenants
    got = _visible_patient_ids(t["db"], t["admin2"])
    assert got == [t["pc"].id], f"clinic_admin of clinic 2 must see only its own patient, got {got}"


def test_tenants_do_not_overlap(two_tenants):
    """The decisive property: the two admins' visible sets are disjoint."""
    t = two_tenants
    a = set(_visible_patient_ids(t["db"], t["admin1"]))
    b = set(_visible_patient_ids(t["db"], t["admin2"]))
    assert a and b, "both admins must see something, or the test proves nothing"
    assert a.isdisjoint(b), f"cross-tenant leak: {a & b}"


def test_nurse_is_isolated_across_tenants(two_tenants):
    """Nurse scoping is per-assignment and must not widen to a whole clinic."""
    t = two_tenants
    n1 = _visible_patient_ids(t["db"], t["nurse1"])
    n2 = _visible_patient_ids(t["db"], t["nurse2"])
    assert sorted(n1) == sorted([t["pa"].id, t["pb"].id])
    assert n2 == [t["pc"].id]
    assert set(n1).isdisjoint(set(n2))


def test_unlisted_role_sees_nothing_against_real_rows(two_tenants):
    """Deny-by-default, executed rather than asserted on clause shape. Before the
    fix this returned every visit in the database."""
    t = two_tenants
    for role in ("reception", "cashier", "some_future_role"):
        t["admin1"].role = role
        assert _visible_patient_ids(t["db"], t["admin1"]) == [], f"{role} must see no visits"
