"""Proof for app/scripts/purge_patients.py.

Verifies against a real Postgres schema (create_all reflects the models' FK
delete rules, so the introspection path is exercised for real) that:

  * a targeted patient is deleted together with its whole referencing graph,
    across all three FK delete-rule branches:
        - RESTRICT / NO ACTION  → doctor_patient, nurse_visit  (recursed & deleted)
        - CASCADE               → patient_vital_sign           (deleted)
        - CASCADE               → rehab_plan.patient_id         (deleted)
  * NOT ONE users row is deleted or changed (credentials are never touched);
  * the seeded QA "Test Patient" survives and is REFUSED as a target;
  * dry-run deletes nothing.

Requires the Postgres harness (TEST_DATABASE_URL). Skipped on the SQLite suite.
"""

import os
import sys

import pytest
from sqlalchemy import text

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="purge cascade is Postgres-only (needs information_schema + real FK rules)",
    ),
    # These assert on the SEEDED accounts -- "the purge must never delete Test
    # Patient" is not a question you can ask without Test Patient. The seeder
    # creates nobody without a password (deliberately: a weak default would be
    # real, working credentials), so without one the tests failed on
    # `assert 0 >= 1` with nothing pointing at the cause. CI's purge-scripts
    # leg sets it, so this skips on a developer machine and still runs there.
    pytest.mark.skipif(
        not (
            os.environ.get("SEED_TEST_USER_PASSWORD")
            or os.environ.get("SEED_TEST_USER_PASSWORD_PATIENT")
        ),
        reason="needs the seeded test accounts: set SEED_TEST_USER_PASSWORD",
    ),
]


def _mk_fake_patient(db, full_name: str, phone: str, clinic_id: int):
    """Create a real user+patient with RESTRICT/CASCADE children."""
    from app.models.user import User
    from app.models.patient import Patient
    from app.models.doctor_patient import DoctorPatient
    from app.models.nurse_visit import NurseVisit
    from app.models.patient_vital_sign import PatientVitalSign
    from app.models.rehab_plan import RehabPlan
    from datetime import date

    u = User(phone=phone, full_name=full_name, role="patient", is_active=True, phone_verified=True)
    db.add(u)
    db.flush()
    p = Patient(user_id=u.id, clinic_id=clinic_id, enrollment_status="active")
    db.add(p)
    db.flush()

    # RESTRICT / NO ACTION children (would block a naive DELETE) ----------------
    db.add(
        DoctorPatient(
            doctor_id=u.id, patient_id=p.id, clinic_id=clinic_id, role="primary", status="active"
        )
    )
    db.add(
        NurseVisit(
            patient_id=p.id,
            patient_name=full_name,
            patient_address="test",
            visit_type="patronage",
            scheduled_date=date.today(),
            scheduled_time="10:00",
            status="scheduled",
            assigned_nurse="n",
        )
    )
    # CASCADE child --------------------------------------------------------------
    db.add(PatientVitalSign(patient_id=p.id, systolic_bp=120, diastolic_bp=80))
    # CASCADE child --------------------------------------------------------------
    db.add(
        RehabPlan(
            patient_id=p.id,
            clinic_id=clinic_id,
            diagnosis="test dx",
            version_number=1.0,
            output_language="en",
        )
    )
    db.flush()
    return u.id, p.id


def _run_purge(argv):
    """Invoke the script's main() with a patched argv; return its exit code."""
    from app.scripts import purge_patients

    old = sys.argv
    sys.argv = ["purge_patients", *argv]
    try:
        return purge_patients.main()
    finally:
        sys.argv = old


def test_purge_deletes_target_graph_but_never_users(test_db):
    db = test_db
    from app.seeds.seed_test_users import seed as seed_test_users
    from app.models.patient import Patient

    # The session-scoped test_db connection must never sit idle-in-transaction at
    # teardown: the autouse TRUNCATE needs ACCESS EXCLUSIVE and would deadlock on a
    # lingering ACCESS SHARE from an uncommitted SELECT. Release it in `finally`.
    try:
        # Seeded QA accounts + their Test Patient (must survive).
        seed_test_users()
        db.commit()

        clinic_id = db.execute(text("SELECT id FROM clinics WHERE slug='default'")).scalar()
        assert db.execute(text("SELECT count(*) FROM patients")).scalar() >= 1  # Test Patient

        # Two fake patients exactly like the ones in the doctor worklist.
        _, p1 = _mk_fake_patient(db, "Sardor Ismoilov", "+998900000001", clinic_id)
        _, p2 = _mk_fake_patient(db, "Malika Abdullaeva", "+998900000002", clinic_id)
        # Production contains patient-scoped audit/evidence tables whose
        # patient_id columns have no FK. They must not be invisible to a purge.
        db.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS purge_unconstrained_patient_events (
                    id bigserial PRIMARY KEY,
                    patient_id bigint NOT NULL,
                    detail text
                )
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO purge_unconstrained_patient_events (patient_id, detail)
                VALUES (:p1, 'first'), (:p2, 'second')
                """
            ),
            {"p1": p1, "p2": p2},
        )
        db.commit()

        users_before = db.execute(text("SELECT count(*) FROM users")).scalar()
        plans_before = db.execute(text("SELECT count(*) FROM rehab_plans")).scalar()

        # DRY-RUN: nothing is deleted.
        assert _run_purge(["--id", str(p1), "--id", str(p2)]) == 0
        db.rollback()
        db.expire_all()
        assert db.query(Patient).filter(Patient.id.in_([p1, p2])).count() == 2, (
            "dry-run must not delete"
        )
        db.rollback()

        # APPLY: both fake patients + their RESTRICT/CASCADE children gone.
        assert (
            _run_purge(["--name", "Sardor Ismoilov", "--name", "Malika Abdullaeva", "--apply"]) == 0
        )
        db.expire_all()
        assert db.query(Patient).filter(Patient.id.in_([p1, p2])).count() == 0
        for tbl in (
            "doctor_patient",
            "nurse_visits",
            "patient_vital_signs",
            "purge_unconstrained_patient_events",
        ):
            cnt = db.execute(
                text(f"SELECT count(*) FROM {tbl} WHERE patient_id = ANY(:ids)"), {"ids": [p1, p2]}
            ).scalar()
            assert cnt == 0, f"{tbl} still has rows for deleted patients"

        # CASCADE branch: plans are clinical data and are erased with the patient.
        assert db.execute(text("SELECT count(*) FROM rehab_plans")).scalar() == plans_before - 2

        # CREDENTIALS: not a single users row was removed.
        assert db.execute(text("SELECT count(*) FROM users")).scalar() == users_before
        # Seeded Test Patient still present.
        assert db.execute(text("SELECT count(*) FROM patients")).scalar() >= 1
    finally:
        db.rollback()
        db.execute(text("DROP TABLE IF EXISTS purge_unconstrained_patient_events"))
        db.commit()


def test_purge_refuses_seeded_test_patient(test_db):
    db = test_db
    from app.seeds.seed_test_users import seed as seed_test_users

    try:
        seed_test_users()
        db.commit()

        users_before = db.execute(text("SELECT count(*) FROM users")).scalar()
        patients_before = db.execute(text("SELECT count(*) FROM patients")).scalar()
        db.rollback()  # release locks before the purge runs on its own connection

        # Target the seeded Test Patient by its phone — must be refused, nothing deleted.
        assert _run_purge(["--phone", "+998901234502", "--apply"]) == 0
        db.expire_all()
        assert db.execute(text("SELECT count(*) FROM users")).scalar() == users_before
        assert db.execute(text("SELECT count(*) FROM patients")).scalar() == patients_before
    finally:
        db.rollback()


def test_orphan_ref_cleanup_removes_only_missing_patients(test_db):
    db = test_db
    from app.seeds.seed_test_users import seed as seed_test_users

    try:
        seed_test_users()
        db.commit()
        existing_patient_id = db.execute(text("SELECT min(id) FROM patients")).scalar()
        assert existing_patient_id is not None
        missing_patient_id = existing_patient_id + 1_000_000

        db.execute(
            text(
                """
                CREATE TABLE purge_unconstrained_patient_events (
                    id bigserial PRIMARY KEY,
                    patient_id bigint NOT NULL,
                    detail text
                )
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO purge_unconstrained_patient_events (patient_id, detail)
                VALUES (:existing, 'preserve'), (:missing, 'delete')
                """
            ),
            {"existing": existing_patient_id, "missing": missing_patient_id},
        )
        db.commit()
        users_before = db.execute(text("SELECT count(*) FROM users")).scalar()
        db.rollback()

        # Dry-run executes the delete but rolls it back.
        assert _run_purge(["--orphan-refs"]) == 0
        assert (
            db.execute(text("SELECT count(*) FROM purge_unconstrained_patient_events")).scalar()
            == 2
        )
        db.rollback()

        assert _run_purge(["--orphan-refs", "--apply"]) == 0
        rows = (
            db.execute(
                text(
                    "SELECT patient_id FROM purge_unconstrained_patient_events ORDER BY patient_id"
                )
            )
            .scalars()
            .all()
        )
        assert rows == [existing_patient_id]
        assert db.execute(text("SELECT count(*) FROM users")).scalar() == users_before
    finally:
        db.rollback()
        db.execute(text("DROP TABLE IF EXISTS purge_unconstrained_patient_events"))
        db.commit()
