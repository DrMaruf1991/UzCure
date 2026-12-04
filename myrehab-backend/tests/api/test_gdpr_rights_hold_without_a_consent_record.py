"""GDPR export, erasure and anonymization work with no patient consent-for-AI record anywhere.

Owner decision 2026-10-09 removed the patient consent-for-AI feature and engine alembic v1214 drops its
table. Before the removal, POST /api/gdpr/export read that table into a consent key of the export and POST
/api/gdpr/delete wrote a withdrawal into it; a dangling reader would now 500 on a missing relation.
Through the real routes on PostgreSQL (migrated schema, so the dropped table is really absent), as the
patient whose doctor delivered a plan:

- the export answers 200 with the patient's record and plans, and carries no consent key at all;
- the erasure completes with no incomplete step, deletes the plan rows, anonymizes the patient row
  and revokes the account (inactive, password replaced).
The table's absence itself is tests/migrations/test_v1214_drop_ai_consent_table.py.
"""

from __future__ import annotations

from tests.features.plan_generation.api.current_plan_fixture import review_fields
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.api.deps import get_current_user, require_verified_doctor
from app.main import app
from tests.features.plan_generation.api import test_approval as approval

_disable_rate_limit = approval._disable_rate_limit
_seed_fk_targets = approval._seed_fk_targets
client = approval.client
db_session = approval.db_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="GDPR rights on the migrated schema require Postgres",
    ),
]

EXPORT_KEYS = {"export_version", "exported_at", "data_controller", "legal_basis", "patient",
               "rehabilitation_plans", "ai_audit_trail"}


@pytest.fixture(autouse=True)
def _erasure_runs_as_the_schema_owner(monkeypatch):
    """Production-equivalent principal for the permission-history erasure.

    Deployed, `app.db.database.engine` connects as the schema owner (staging DATABASE_URL user
    myrehabadmin, read 2026-10-10), and source_permission_erasure requires that owner
    (current_user owns the tables). The gate's TEST_DATABASE_URL is the cluster superuser, which
    owns nothing, so the real erasure was refused there (Fable FN-5). The guard is not weakened:
    the erasure runs unchanged, as the role that owns `patients`, exactly as deployed.
    """
    from app.db import database
    from app.services import source_permission_erasure as erasure

    def as_owner(patient_id, user_id, clinic_id):
        with database.engine.begin() as connection:
            owner = connection.execute(text(
                "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = to_regclass('public.patients')"
            )).scalar()
            if owner:
                connection.execute(text(f'SET LOCAL ROLE "{owner}"'))
            return erasure.erase_on_connection(connection, patient_id, user_id, clinic_id)

    monkeypatch.setattr(erasure, "erase_source_permissions", as_owner)


def test_export_delete_and_anonymize_hold_without_any_consent_record(client, db_session):
    job_id = approval._seed_current_job(db_session)
    try:
        delivered = client.post(
            f"/api/plans/jobs/{job_id}/approve-activate",
            json={**review_fields(client, job_id), "expected_patient_id": approval._TEST_PATIENT_ID,
                  "expected_edit_count": 0},
        )
        assert delivered.status_code == 201, delivered.text
        plan_id = delivered.json()["plan_id"]

        patient = SimpleNamespace(id=approval._TEST_DOCTOR_ID, user_id=approval._TEST_DOCTOR_ID, role="patient",
                                  is_active=True, phone_verified=True)
        app.dependency_overrides.pop(require_verified_doctor(), None)
        app.dependency_overrides[get_current_user] = lambda: patient

        exported = client.post("/api/gdpr/export")
        assert exported.status_code == 200, exported.text
        body = exported.json()
        assert EXPORT_KEYS <= set(body), sorted(EXPORT_KEYS - set(body))
        assert [key for key in body if "consent" in key] == [], sorted(body)
        assert "consent" not in exported.text.lower()
        plans = {p["plan_id"]: p for p in body["rehabilitation_plans"]}
        assert plans[plan_id]["patient_actionable"] is True, plans

        erased = client.post("/api/gdpr/delete")
        assert erased.status_code == 200, erased.text
        outcome = erased.json()
        assert (outcome["status"], outcome["incomplete_steps"]) == ("completed", []), outcome
        assert outcome["action"] == "anonymized"

        db_session.expire_all()
        row = db_session.execute(text(
            "SELECT u.is_active, u.hashed_password, p.diagnosis FROM users u JOIN patients p ON p.user_id = u.id "
            "WHERE p.id = :pid"), {"pid": approval._TEST_PATIENT_ID}).one()
        # diagnosis is EncryptedString at rest (app/models/patient.py:55): the raw column holds
        # ciphertext, so the anonymised value is read back through the model's own decryption.
        from app.models.patient import Patient

        stored = db_session.get(Patient, approval._TEST_PATIENT_ID)
        assert row.diagnosis != "DELETED", "diagnosis must stay encrypted at rest"
        assert (row.is_active, row.hashed_password, stored.diagnosis) == (False, "DELETED_GDPR", "DELETED")
        assert db_session.execute(text(
            "SELECT count(*) FROM plan_exercises WHERE plan_id = :plan"), {"plan": plan_id}).scalar() == 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        approval._cleanup_job(db_session, job_id)
