"""N+1 regression guard for the clinic-admin and MDT list endpoints.

These list endpoints previously issued ~4 queries PER row (patients/doctors) or
one lazy members-load PER team (mdt), so query count scaled with the page size.
They were fixed to batch/eager-load in a CONSTANT number of queries.

This gate proves the property that matters and cannot be eyeballed: the SQL
statement count for each endpoint does NOT grow with the number of rows. It
counts statements at a SMALL and a LARGE seed and asserts they are equal (a tiny
tolerance absorbs per-request session/RLS variance that does not scale). If a
future change reintroduces a per-row query, the large count jumps and this fails.

Requires Postgres; skips on SQLite.
"""
from tests.session_cookies import access_token as _session_access_token
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="N+1 gate requires Postgres",
    ),
]

from sqlalchemy import event
from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.core.encryption import hash_field
from app.db.database import SessionLocal, engine
from app.main import app

PWD = "NplusGate123!"
# Slack for per-request statements that are constant w.r.t. N (e.g. auth/session,
# an RLS SET LOCAL). Must be far below the per-row cost the fix removed.
_TOLERANCE = 3


def _seed(slug, n, base):
    """Seed clinic `slug` with n patients (assigned + planned), n doctors, and n
    mdt teams (3 members each). Returns (clinic_admin_phone, admin_phone,
    lead_doctor_phone).

    `base` is a small int giving each clinic a disjoint phone block. Phones are
    always valid Uzbek numbers: '+998' + 9 digits (_normalize_uz_phone requires
    exactly 12 digits starting 998)."""
    from app.models.clinic import Clinic
    from app.models.user import User
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.rehab_plan import RehabPlan
    from app.models.mdt import MdtTeam, MdtMember

    def ph(kind_index):
        return f"+998{base * 10_000_000 + kind_index:09d}"

    db = SessionLocal()

    def goc(m, d=None, **k):
        o = db.query(m).filter_by(**k).first()
        if o:
            return o
        o = m(**{**k, **(d or {})})
        db.add(o)
        db.flush()
        return o

    def user(phone, name, role):
        u = db.query(User).filter_by(phone_hash=hash_field(phone)).first()
        if not u:
            u = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
            u.phone = phone
            u.full_name = name
            db.add(u)
            db.flush()
        return u

    c = goc(Clinic, slug=slug, d={"name": slug})
    cadm_phone, admin_phone = ph(1), ph(2)
    cadm = user(cadm_phone, "CAdm", "clinic_admin")
    goc(DoctorClinicMembership, doctor_user_id=cadm.id, clinic_id=c.id, d={"status": "active"})
    user(admin_phone, "Root", "admin")

    docs = []
    for i in range(n):
        du = user(ph(100 + i), f"Doc {i}", "doctor")
        goc(Doctor, user_id=du.id, d={"is_verified": True, "specialty": "neurology"})
        goc(DoctorClinicMembership, doctor_user_id=du.id, clinic_id=c.id, d={"status": "active"})
        docs.append(du)
    for i in range(n):
        pu = user(ph(1000 + i), f"Pat {i}", "patient")
        p = db.query(Patient).filter_by(clinic_id=c.id, user_id=pu.id).first()
        if not p:
            p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="dx")
            db.add(p)
            db.flush()
        d = docs[i % len(docs)]
        goc(DoctorPatient, doctor_id=d.id, patient_id=p.id, clinic_id=c.id, d={"status": "active"})
        if not db.query(RehabPlan).filter_by(patient_id=p.id).first():
            db.add(RehabPlan(patient_id=p.id, clinic_id=c.id, version_number=1, diagnosis="dx",
                             status="active", doctor_id=d.id))
            db.flush()
    for i in range(n):
        pu = user(ph(5000 + i), f"TPat {i}", "patient")
        p = db.query(Patient).filter_by(clinic_id=c.id, user_id=pu.id).first()
        if not p:
            p = Patient(clinic_id=c.id, user_id=pu.id, enrollment_status="active", diagnosis="dx")
            db.add(p)
            db.flush()
        t = MdtTeam(patient_id=p.id, clinic_id=c.id, lead_doctor_id=docs[0].id, is_active=True)
        db.add(t)
        db.flush()
        for j in range(3):
            db.add(MdtMember(team_id=t.id, user_id=docs[j].id, name=f"M{j}", role="physician",
                             is_active=True))
    db.commit()
    db.close()
    return cadm_phone, admin_phone, ph(100)


def _client(phone, slug):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"phone": phone, "password": PWD},
               headers={"X-Clinic-Slug": slug})
    assert r.status_code == 200, r.text[:200]
    c.cookies.clear()
    return c, {"Authorization": f"Bearer {_session_access_token(r)}", "X-Clinic-Slug": slug}


def _count_sql(client, hdr, url):
    counter = {"n": 0}

    def _listen(conn, cursor, statement, params, context, executemany):
        counter["n"] += 1

    event.listen(engine, "after_cursor_execute", _listen)
    try:
        r = client.request("GET", url, headers=hdr)
        assert r.status_code == 200, f"{url}: {r.status_code} {r.text[:150]}"
    finally:
        event.remove(engine, "after_cursor_execute", _listen)
    return counter["n"]


@pytest.mark.parametrize(
    "role,url",
    [
        ("clinic_admin", "/api/clinic/patients?per_page=100"),
        ("clinic_admin", "/api/clinic/doctors"),
        # The lead doctor of every team. Ran as the system admin until
        # 2026-09-29; MDT teams are clinical and the admin is refused now.
        ("doctor", "/api/mdt/teams?limit=100"),
    ],
)
def test_list_endpoint_query_count_is_constant_in_n(role, url):
    ca_small, ad_small, doc_small = _seed("np_gate_s", 3, 1)
    ca_large, ad_large, doc_large = _seed("np_gate_l", 18, 2)

    small_phone, small_slug = (
        {"clinic_admin": ca_small, "admin": ad_small, "doctor": doc_small}[role], "np_gate_s"
    )
    large_phone, large_slug = (
        {"clinic_admin": ca_large, "admin": ad_large, "doctor": doc_large}[role], "np_gate_l"
    )

    cs, hs = _client(small_phone, small_slug)
    cl, hl = _client(large_phone, large_slug)

    n_small = _count_sql(cs, hs, url)
    n_large = _count_sql(cl, hl, url)

    assert n_large <= n_small + _TOLERANCE, (
        f"N+1 regression on {url}: SQL statements grew from {n_small} (3 rows) to "
        f"{n_large} (18 rows). The endpoint must issue a constant number of queries "
        f"regardless of row count — a per-row query was reintroduced."
    )
