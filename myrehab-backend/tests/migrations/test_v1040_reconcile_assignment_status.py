"""v1040 reconciles ONLY stale rows (status='active' + episode_ended_at set),
leaving every other assignment untouched. Runs the real migration upgrade()."""
import importlib.util
import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.doctor_patient import DoctorPatient
from tests.conftest_sqlite_helper import (
    create_all_sqlite_safe,
    drop_all_sqlite_safe,
    relax_check_constraints,
)

_MIGRATION = (
    pathlib.Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "v1040_reconcile_assignment_status.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("v1040_mig", _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dp(**kw):
    base = dict(doctor_id=1, patient_id=1, clinic_id=1, role="primary", status="active")
    base.update(kw)
    return DoctorPatient(**base)


def test_v1040_reconciles_only_stale_active_rows():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    relax_check_constraints(engine)  # seed legacy pre-constraint rows
    create_all_sqlite_safe(engine, Base)
    Session = sessionmaker(bind=engine)
    db = Session()
    ended = datetime.now(timezone.utc)

    live = _dp(patient_id=10, status="active", episode_ended_at=None)  # keep active
    stale = _dp(patient_id=11, status="active", episode_ended_at=ended)  # -> inactive
    stale_with_reason = _dp(
        patient_id=12, status="active", episode_ended_at=ended, ended_reason="x"
    )  # -> inactive, reason preserved
    already_inactive = _dp(
        patient_id=13, status="inactive", episode_ended_at=ended, ended_reason="unassigned"
    )  # untouched
    completed = _dp(
        patient_id=14, status="completed", episode_ended_at=ended, ended_reason="done"
    )  # untouched
    db.add_all([live, stale, stale_with_reason, already_inactive, completed])
    db.commit()

    mod = _load_migration()
    conn = engine.connect()
    mod.op = SimpleNamespace(get_bind=lambda: conn)
    mod.upgrade()
    conn.commit()
    conn.close()

    rows = {
        pid: (status, reason)
        for pid, status, reason in db.execute(
            text("SELECT patient_id, status, ended_reason FROM doctor_patient")
        ).all()
    }
    db.close()
    drop_all_sqlite_safe(engine, Base)

    assert rows[10] == ("active", None)  # live assignment untouched
    assert rows[11] == ("inactive", "reconciled_stale_status")  # stale closed + sentinel
    assert rows[12] == ("inactive", "x")  # stale closed, existing reason preserved
    assert rows[13] == ("inactive", "unassigned")  # already closed, untouched
    assert rows[14] == ("completed", "done")  # terminal, untouched


def test_v1040_is_idempotent():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    relax_check_constraints(engine)  # seed legacy pre-constraint rows
    create_all_sqlite_safe(engine, Base)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(_dp(patient_id=20, status="active", episode_ended_at=datetime.now(timezone.utc)))
    db.commit()

    mod = _load_migration()
    conn = engine.connect()
    mod.op = SimpleNamespace(get_bind=lambda: conn)
    mod.upgrade()
    conn.commit()
    remaining = conn.execute(
        text(
            "SELECT count(*) FROM doctor_patient "
            "WHERE status='active' AND episode_ended_at IS NOT NULL"
        )
    ).scalar()
    # Second run is a no-op.
    mod.upgrade()
    conn.commit()
    conn.close()
    db.close()
    drop_all_sqlite_safe(engine, Base)
    assert remaining == 0
