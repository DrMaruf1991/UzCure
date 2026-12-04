"""Global clinician accounting is a scalar read with no lasting RLS bypass."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.features.plan_generation.infrastructure.media_capacity import (
    _active_doctor_import_count,
    reserve_import,
)
from app.features.plan_generation.infrastructure.media_service import MediaBindingError
from app.models.plan_media_import import PlanMediaImport
from tests.unit.test_confirmed_plan_media import SCOPE, db  # noqa: F401


def test_global_other_clinic_leases_block_a_new_import(db):  # noqa: F811
    db.add_all(
        PlanMediaImport(
            id=f"other-clinic-{i}",
            job_id=f"other-job-{i}",
            doctor_id=7,
            clinic_id=2,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        for i in range(5)
    )
    db.commit()
    with pytest.raises(MediaBindingError) as error:
        reserve_import(db, **SCOPE)
    assert error.value.status == 429


def test_other_doctor_and_expired_imports_do_not_consume_capacity(db):  # noqa: F811
    now = datetime.now(timezone.utc)
    db.add_all(
        PlanMediaImport(
            id=f"different-{i}",
            job_id=f"different-job-{i}",
            doctor_id=8,
            clinic_id=2,
            expires_at=now + timedelta(minutes=1),
        )
        for i in range(5)
    )
    db.add(
        PlanMediaImport(
            id="expired",
            job_id="old",
            doctor_id=7,
            clinic_id=2,
            expires_at=now - timedelta(minutes=1),
        )
    )
    db.commit()
    assert _active_doctor_import_count(db, doctor_id=7, now=now) == 0
    assert reserve_import(db, **SCOPE)


@pytest.mark.parametrize("failure", [None, "settings", "aggregate", "rollback"])
def test_postgres_scope_always_rolled_back_without_orm_flush(failure):
    connection = Mock(dialect=SimpleNamespace(name="postgresql"))
    savepoint = connection.begin_nested.return_value
    scalar = Mock()
    scalar.scalar_one.return_value = 4
    connection.execute.side_effect = (
        RuntimeError("settings failed")
        if failure == "settings"
        else [None, RuntimeError("count failed") if failure == "aggregate" else scalar]
    )
    if failure == "rollback":
        savepoint.rollback.side_effect = RuntimeError("scope restore failed")
    session = Mock()
    session.connection.return_value = connection
    now = datetime.now(timezone.utc)
    if failure:
        with pytest.raises(RuntimeError):
            _active_doctor_import_count(session, doctor_id=7, now=now)
    else:
        assert _active_doctor_import_count(session, doctor_id=7, now=now) == 4
    savepoint.rollback.assert_called_once()
    savepoint.commit.assert_not_called()
    session.begin_nested.assert_not_called()
    session.flush.assert_not_called()
    session.query.assert_not_called()
    assert connection.invalidate.called is (failure == "rollback")
    if failure not in ("settings",):
        query, parameters = connection.execute.call_args.args
        assert (
            str(query)
            == "SELECT count(*) FROM plan_media_imports WHERE doctor_id = :doctor_id AND expires_at > :now"
        )
        assert parameters == {"doctor_id": 7, "now": now}


def test_nonpostgres_scalar_uses_no_rls_settings_or_savepoint():
    connection = Mock(dialect=SimpleNamespace(name="sqlite"))
    connection.execute.return_value.scalar_one.return_value = 2
    session = Mock()
    session.connection.return_value = connection
    assert _active_doctor_import_count(session, doctor_id=7, now=datetime.now(timezone.utc)) == 2
    connection.begin_nested.assert_not_called()
    assert connection.execute.call_count == 1
