"""F3: automatic confirmation neither commits the request's work nor blocks the request.

External review finding 3, executed on Postgres through the real dependency:

- `_hold_a_doctor_without_a_specialty` called `db.commit()` on the request session. Whatever
  that session held at that point was committed with the confirmation: an object added by
  an earlier dependency is persisted even though the request later fails and rolls back.
- a failing confirmation write escaped `get_current_user`, so every authenticated request
  of that doctor answered 500, including GET /auth/session-context and POST /auth/logout,
  and it failed again on every request while the choice stayed pending.

Requires Postgres; skips on SQLite.
"""

import os
from types import SimpleNamespace

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty confirmation transaction journey requires Postgres",
    ),
]

from app.db.database import SessionLocal  # noqa: E402
from tests.features.api_health._specialty_world import (  # noqa: E402
    audits,
    build_world,
    doctor_row,
    login,
)

READY = "+998955330001"


@pytest.fixture
def world():
    # Pending choice, every confirmation condition already true: the next request confirms.
    return build_world(
        {
            READY: {
                "verified": True,
                "membership": "active",
                "specialty": "neurology",
                "status": "pending",
            }
        }
    )


@pytest.mark.asyncio
async def test_confirmation_does_not_commit_other_work_of_the_request(world):
    from app.api.deps import _hold_a_doctor_without_a_specialty
    from app.models.clinic import Clinic
    from app.models.user import User

    db = SessionLocal()
    user = db.query(User).filter(User.id == world[READY]).one()
    # Work of the request that has not been committed (and will be rolled back).
    db.add(Clinic(slug="uncommitted_request_work", name="uncommitted"))
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(enforce_doctor_specialty=True)),
        url=SimpleNamespace(path="/api/doctor/approvals"),
        method="GET",
    )
    await _hold_a_doctor_without_a_specialty(request, db, user, False)
    db.rollback()
    db.close()

    check = SessionLocal()
    try:
        leaked = check.query(Clinic).filter(Clinic.slug == "uncommitted_request_work").count()
    finally:
        check.close()
    assert leaked == 0, "the confirmation committed the request's own uncommitted work"
    assert doctor_row(world[READY]).specialty_status == "verified"


def test_a_failing_confirmation_does_not_block_session_context_or_logout(world, monkeypatch):
    import app.services.doctor_specialty as service

    real_audit = service._audit

    def audit_that_violates_a_foreign_key(*args, **kwargs):
        row = real_audit(*args, **kwargs)
        row.changed_by_user_id = 2_000_000_000
        return row

    monkeypatch.setattr(service, "_audit", audit_that_violates_a_foreign_key)
    client, headers = login(READY, raise_server_exceptions=False)

    context = client.get("/api/auth/session-context", headers=headers)
    assert context.status_code == 200, context.text[:300]
    assert doctor_row(world[READY]).specialty_status == "pending"

    logout = client.post("/api/auth/logout", headers=headers)
    assert logout.status_code == 200, logout.text[:300]

    # Once the write can succeed, the next request confirms it.
    monkeypatch.undo()
    client, headers = login(READY)
    assert client.get("/api/eb-feed/profession", headers=headers).json()["status"] == "verified"
    assert [a.reason for a in audits(world[READY])].count(
        "auto_confirmed_by_system_admin_policy"
    ) == 1
