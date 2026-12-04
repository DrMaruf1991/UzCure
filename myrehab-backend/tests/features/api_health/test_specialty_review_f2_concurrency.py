"""F2: concurrent specialty writers on one doctor serialize on the doctor row.

External review finding 2, executed on Postgres with two real sessions and a barrier placed
after each writer's reads and before its writes (its first flush):

- two first declarations with different specialties: without a lock both read the
  placeholder, both are accepted as "initial_declaration", and the later commit silently
  replaces a specialty that was already confirmed;
- two reconciliations of the same pending choice: both write an automatic confirmation.

With the row lock the second writer cannot reach the barrier until the first commits
(the barrier times out), then re-reads the committed row.

Requires Postgres; skips on SQLite.
"""

import os
import threading

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty concurrency journey requires Postgres",
    ),
]

from app.db.database import SessionLocal  # noqa: E402
from tests.features.api_health._specialty_world import (  # noqa: E402
    audits,
    barrier_after_reads,
    build_world,
    declare_as,
    doctor_row,
)

FIRST, PENDING = "+998955320001", "+998955320002"


@pytest.fixture
def world():
    return build_world(
        {
            FIRST: {"verified": True, "membership": "active"},
            PENDING: {
                "verified": True,
                "membership": "active",
                "specialty": "neurology",
                "status": "pending",
            },
        }
    )


def _race(work, args):
    barrier = threading.Barrier(2, timeout=3)
    results, errors = {}, {}

    def run(name, arg):
        session = SessionLocal()
        barrier_after_reads(session, barrier)
        try:
            results[name] = work(session, arg)
        except Exception as exc:  # noqa: BLE001 - recorded and asserted below
            session.rollback()
            errors[name] = exc
        finally:
            session.close()

    threads = [threading.Thread(target=run, args=(name, arg)) for name, arg in args]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results, errors


def test_concurrent_first_declarations_do_not_both_win(world):
    uid = world[FIRST]
    results, errors = _race(
        lambda session, specialty: declare_as(uid, specialty, session=session),
        [("a", "cardiology"), ("b", "rheumatology")],
    )

    assert not errors, errors
    statuses = sorted(r["status"] for r in results.values())
    assert statuses == ["saved", "specialty_change_requires_review"], results
    saved = next(r for r in results.values() if r["status"] == "saved")
    assert doctor_row(uid).specialty == saved["specialty"]
    assert [a.reason for a in audits(uid)].count("initial_declaration") == 1


def test_concurrent_reconciliations_confirm_once(world):
    from app.models.doctor import Doctor
    from app.services.doctor_specialty import reconcile_specialty_confirmation

    uid = world[PENDING]

    def reconcile(session, _):
        doctor = session.query(Doctor).filter(Doctor.user_id == uid).one()
        done = reconcile_specialty_confirmation(session, doctor)
        session.commit()
        return done

    results, errors = _race(reconcile, [("a", None), ("b", None)])

    assert not errors, errors
    assert sorted(results.values()) == [False, True], results
    assert [a.reason for a in audits(uid)].count("auto_confirmed_by_system_admin_policy") == 1
    assert doctor_row(uid).specialty_status == "verified"


def _locks_doctor_row(session) -> list:
    from sqlalchemy import event

    seen: list = []

    @event.listens_for(session, "do_orm_execute")
    def _spy(state):
        statement = state.statement
        tables = {
            getattr(t, "name", None) for t in getattr(statement, "get_final_froms", lambda: [])()
        }
        if getattr(statement, "_for_update_arg", None) is not None and "doctors" in tables:
            seen.append(statement)

    return seen


@pytest.mark.parametrize("writer", ["declare", "reconcile", "assign", "propose", "review"])
def test_every_specialty_writer_takes_the_doctor_row_lock(world, writer):
    from app.models.doctor import Doctor
    from app.services import doctor_specialty as service

    uid = world[PENDING]
    session = SessionLocal()
    try:
        locks = _locks_doctor_row(session)
        doctor = session.query(Doctor).filter(Doctor.user_id == uid).one()
        if writer == "declare":
            declare_as(uid, "neurology", session=session)
        elif writer == "reconcile":
            service.reconcile_specialty_confirmation(session, doctor)
        elif writer == "assign":
            service.assign_specialty(
                session,
                doctor,
                "urology",
                None,
                actor_user_id=world["admin"],
                reason="assigned_by_system_admin",
            )
        elif writer == "propose":
            service.propose_specialty(
                session,
                doctor,
                "urology",
                None,
                actor_user_id=world["admin"],
                reason="proposed_by_clinic_admin",
            )
        else:
            service.request_specialty_change(session, doctor, "urology", [], actor_user_id=uid)
            session.flush()
            locks.clear()
            service.resolve_specialty_change(
                session, doctor, approve=False, actor_user_id=world["admin"]
            )
        assert locks, f"{writer} decided without the doctor row lock"
    finally:
        session.rollback()
        session.close()
