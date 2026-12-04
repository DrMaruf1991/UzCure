"""Behavioral verification that privileged admin mutations write security audit rows.

Proves, by executing the real endpoints through TestClient against a real (in-memory)
DB, that:
  * a successful privileged mutation writes exactly one AuditLog row with the correct
    actor / action / resource fields,
  * a *failed* mutation (404, before the action) writes NO audit row (no over-auditing
    of attempts that never changed state),
  * the audit helper is non-fatal: a broken session never propagates an exception.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.audit_log import AuditLog
from app.models.doctor import Doctor
from app.models.doctor_review import DoctorReview
from app.models.provider_credit_topup import ProviderCreditTopup
from app.models.user import User
from app.services.admin_audit import record_admin_action
from tests.fixture_schema import create_tables, drop_tables

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    AuditLog.__table__,
    ProviderCreditTopup.__table__,
]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    state = {"user": None}

    def override_get_db():
        yield db_session

    def override_get_current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return state["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user
    app.dependency_overrides[get_current_clinic_id] = lambda: 1

    with TestClient(app) as c:

        def auth_as(user):
            state["user"] = SimpleNamespace(
                id=user.id, role=user.role, is_active=True, full_name="A"
            )

        yield c, auth_as

    app.dependency_overrides.clear()


def _admin(db):
    u = User(role="admin", is_active=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _audits(db, **filters):
    q = db.query(AuditLog)
    for k, v in filters.items():
        q = q.filter(getattr(AuditLog, k) == v)
    return q.all()


def test_delete_user_writes_audit(client, db_session):
    c, auth_as = client
    admin = _admin(db_session)
    target = User(role="patient", is_active=True)
    db_session.add(target)
    db_session.commit()
    db_session.refresh(target)

    auth_as(admin)
    r = c.delete(f"/api/admin/users/{target.id}")
    assert r.status_code == 200, r.text

    rows = _audits(db_session, resource_type="user", action="delete")
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == admin.id
    assert row.actor_role == "admin"
    assert row.resource_id == str(target.id)
    assert row.success == "true"
    assert row.event_type == "admin.user.delete"


def test_failed_delete_writes_no_audit(client, db_session):
    c, auth_as = client
    admin = _admin(db_session)
    auth_as(admin)
    r = c.delete("/api/admin/users/999999")  # nonexistent -> 404 before action
    assert r.status_code == 404
    assert _audits(db_session, resource_type="user", action="delete") == []


def test_verify_doctor_writes_audit(client, db_session):
    c, auth_as = client
    admin = _admin(db_session)
    doc_user = User(role="doctor", is_active=True)
    db_session.add(doc_user)
    db_session.commit()
    db_session.refresh(doc_user)
    db_session.add(Doctor(user_id=doc_user.id))
    db_session.commit()

    auth_as(admin)
    r = c.post(
        "/api/admin/doctors/verify",
        json={"doctor_user_id": doc_user.id, "approve": True, "license_number": "TEST-1"},
    )
    assert r.status_code == 200, r.text

    rows = _audits(db_session, resource_type="doctor", action="verify")
    assert len(rows) == 1
    assert rows[0].actor_id == admin.id
    assert rows[0].resource_id == str(doc_user.id)


def test_provider_topup_writes_audit(client, db_session):
    c, auth_as = client
    admin = _admin(db_session)
    auth_as(admin)
    r = c.post("/api/admin/providers/claude/topup", json={"amount_usd": 50.0})
    assert r.status_code == 200, r.text

    rows = _audits(db_session, resource_type="provider", action="topup")
    assert len(rows) == 1
    assert rows[0].actor_id == admin.id
    assert rows[0].resource_id == "claude"


def test_record_admin_action_is_nonfatal():
    """A broken session must not raise out of the helper."""

    class _BrokenSession:
        def add(self, *_a, **_k):
            raise RuntimeError("db down")

        def commit(self):
            raise RuntimeError("db down")

        def rollback(self):
            raise RuntimeError("rollback also down")

    # Must return None and swallow everything.
    assert (
        record_admin_action(
            _BrokenSession(),
            actor=SimpleNamespace(id=1, role="admin"),
            action="delete",
            resource_type="user",
            resource_id=1,
        )
        is None
    )


# ---------------------------------------------------------------------------
# RECURRENCE GATE (P0-4)
# ---------------------------------------------------------------------------
# The original defect was "privileged admin/clinic_admin mutations write no
# security audit row." This gate makes that bug class unable to recur silently:
# every state-mutating route on an admin-surface router MUST either call
# record_admin_action(...) or be listed in AUDIT_EXEMPT with a documented reason.
# A new un-audited admin mutation (or a stale exemption) fails CI.

import ast as _ast
import pathlib as _pathlib

# Admin-surface router source files (relative to backend/).
_ADMIN_ROUTER_FILES = [
    "app/api/endpoints/admin.py",
    "app/api/endpoints/clinic_admin.py",
    "app/api/endpoints/clinics.py",
    "app/api/endpoints/admin_llm.py",
    "app/api/endpoints/internal_rewards.py",
    "app/api/endpoints/admin_evidence_cache.py",
    "app/api/endpoints/prompt_admin.py",
    "app/api/endpoints/retraction_api.py",
    "app/api/endpoints/audit_chain_admin.py",
    "app/api/endpoints/admin_vector_search.py",
    "app/features/admin_exercise_suggestions/api/routes.py",
]

# Mutating routes intentionally NOT writing a security audit row, each with a
# reviewed reason. Removing audit from any of these (or adding a new admin
# mutation) without updating this map will fail the gate below.
_AUDIT_EXEMPT = {
    # Prompt-config ops: the mutation is performed by the prompt_versioning
    # service and these handlers take no request-scoped db Session to write through.
    "register_prompt": "prompt-config via prompt_versioning service; no request db session",
    "activate_prompt_version": "prompt-config via prompt_versioning service; no request db session",
    # Evidence-cache maintenance: bulk reference-data population (non account/PHI).
    "ingest_single": "evidence-cache maintenance ingest (reference data, non-PHI)",
    "bulk_ingest": "evidence-cache bulk maintenance ingest (reference data, non-PHI)",
    # Retraction maintenance.
    "trigger_scan": "retraction scan trigger (bulk maintenance, non-PHI)",
    "review_retraction": "retraction status review; persistence via service path - service-layer audit deferred",
    # Audit-chain maintenance (self-referential / read-only).
    "verify_audit_chain_anchor": "read-only audit-chain integrity verification",
    "run_audit_chainer": "audit-chain maintenance run (self-referential)",
    "acknowledge_audit_chain_break": "the acknowledgement IS a signed, chained audit_logs row (NEW-2)",
    # Pure tooling / diagnostics: no persistent account/PHI mutation.
    "embed_guideline_chunks": "embedding maintenance tooling (non-PHI)",
    "test_vector_search": "read-only vector-search diagnostic",
    # Closed route: always answers 410 and changes nothing.
    "create_user_from_admin": "closed route; always 410, no mutation",
}

_MUTATING_METHODS = {"post", "put", "patch", "delete"}


def _calls_record_admin_action(func_node) -> bool:
    for c in _ast.walk(func_node):
        if isinstance(c, _ast.Call):
            f = c.func
            if isinstance(f, _ast.Name) and f.id == "record_admin_action":
                return True
    return False


def test_privileged_admin_mutations_are_audited_or_exempt():
    offenders = []
    exempt_seen = set()
    for rel in _ADMIN_ROUTER_FILES:
        p = _pathlib.Path(rel)
        assert p.exists(), f"admin-surface file missing (update the gate): {rel}"
        tree = _ast.parse(p.read_text())
        for n in _ast.walk(tree):
            if not isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                continue
            methods = sorted(
                {
                    d.func.attr
                    for d in n.decorator_list
                    if isinstance(d, _ast.Call)
                    and isinstance(d.func, _ast.Attribute)
                    and d.func.attr in _MUTATING_METHODS
                }
            )
            if not methods:
                continue
            if _calls_record_admin_action(n):
                continue
            if n.name in _AUDIT_EXEMPT:
                exempt_seen.add(n.name)
                continue
            offenders.append(f"{rel}::{n.name} ({','.join(methods)})")

    assert not offenders, (
        "Privileged admin mutation(s) with no security audit trail. Add "
        "record_admin_action(db, actor=..., action=..., resource_type=..., "
        "resource_id=...) to each handler, or document it in _AUDIT_EXEMPT with a "
        "reason:\n  " + "\n  ".join(offenders)
    )

    stale = set(_AUDIT_EXEMPT) - exempt_seen
    assert not stale, (
        "_AUDIT_EXEMPT lists handlers that are now audited or no longer exist; "
        f"remove them: {sorted(stale)}"
    )
