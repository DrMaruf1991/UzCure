"""77 authorization filters depend on ONE database constraint. Pin it.

WHY THIS TEST EXISTS
--------------------
An AST census of every `DoctorPatient` query found 102 statements: 22 filter on
both `status` and `episode_ended_at`, and 77 filter on `status == "active"`
alone. The obvious reading is "77 authorization checks are missing a guard".

That reading is WRONG, and this test is the reason it stays wrong.

    ck_doctor_patient_active_episode_open
        CHECK (status <> 'active' OR episode_ended_at IS NULL)

The constraint makes a live-status row with an ended episode UNREPRESENTABLE.
Verified against production 2026-07-27 by attempting the insert:

    INSERT INTO doctor_patient (..., status='active', episode_ended_at=now())
      -> ERROR: violates check constraint "ck_doctor_patient_active_episode_open"

So `status == "active"` already excludes every ended episode, and the 77 sites
are correct — provably, not incidentally. All seven code paths that end an
episode also set a non-active status, which is why they never violated it.

THE RISK THIS PINS
------------------
The constraint is a SINGLE POINT OF FAILURE for 77 authorization checks. Drop
it, rename it, or write a model that omits it, and every one of those filters
becomes insufficient simultaneously — silently, with no test failing and no
error anywhere. That is exactly the shape of defect this codebase keeps
producing: a guarantee that holds by convention until one day it doesn't.

Two sites genuinely WERE broken and were found by live reproduction, not by the
census — both omitted `status` entirely rather than just `episode_ended_at`:

  * `check_ownership`  reported a discharged patient as owned (fixed 0e634ba)
  * `nurse_visits._visit_access_filter` filtered on `doctor_id` ALONE and let a
    discharged doctor read the patient's visit (fixed d56262c)
"""

from __future__ import annotations

import datetime as _dt

import pytest
from sqlalchemy import create_engine, inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.database import Base
from app.models.doctor_patient import DoctorPatient

CONSTRAINT = "ck_doctor_patient_active_episode_open"


def test_the_model_declares_the_constraint():
    """It must be in the MODEL, not only in a migration — a database built from
    the models (tests, a fresh environment) would otherwise lack it while the
    authorization filters still assume it."""
    names = {c.name for c in DoctorPatient.__table__.constraints if getattr(c, "name", None)}
    assert CONSTRAINT in names, (
        f"{CONSTRAINT} is missing from the model. 77 authorization filters rely "
        "on `status == 'active'` being sufficient, which is only true while this "
        "constraint exists."
    )


def test_the_constraint_expresses_the_right_rule():
    for c in DoctorPatient.__table__.constraints:
        if getattr(c, "name", None) == CONSTRAINT:
            text = str(c.sqltext).lower().replace("'", "")
            assert "status" in text and "episode_ended_at" in text
            assert "active" in text
            return
    pytest.fail(f"{CONSTRAINT} not found on the model")


def test_a_live_status_row_with_an_ended_episode_is_rejected():
    """THE BEHAVIOUR, executed — not inferred from the declaration.

    Mirrors the production check: the same insert is rejected there.
    """
    engine = create_engine("sqlite://")
    engine.dialect.supports_native_boolean = True
    Base.metadata.create_all(engine, tables=[DoctorPatient.__table__])
    db = sessionmaker(bind=engine)()

    db.add(
        DoctorPatient(
            doctor_id=1,
            patient_id=1,
            clinic_id=22,
            status="active",
            episode_ended_at=_dt.datetime(2026, 7, 23, 12, 34),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_the_two_lawful_shapes_are_still_accepted():
    """Must not over-constrain: a live assignment and a closed episode are both
    legitimate rows."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[DoctorPatient.__table__])
    db = sessionmaker(bind=engine)()

    db.add(DoctorPatient(doctor_id=1, patient_id=1, clinic_id=22, status="active"))
    db.commit()
    db.add(
        DoctorPatient(
            doctor_id=1,
            patient_id=2,
            clinic_id=22,
            status="inactive",
            episode_ended_at=_dt.datetime(2026, 7, 23, 12, 34),
        )
    )
    db.commit()
    assert db.query(DoctorPatient).count() == 2


def test_the_constraint_survives_into_a_created_schema():
    """A model declaration that does not reach the emitted DDL protects nothing."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[DoctorPatient.__table__])
    ddl = sa_inspect(engine).get_check_constraints("doctor_patient")
    assert any(c.get("name") == CONSTRAINT for c in ddl), (
        f"{CONSTRAINT} is declared but not emitted into the schema"
    )


def test_every_episode_writer_also_clears_the_active_status():
    """The application-side half of the same invariant.

    All seven paths that set `episode_ended_at` also set a non-active status. If
    an eighth is added that does not, the constraint above rejects the write at
    the database — loudly — instead of silently widening 77 authorization
    filters. This test documents the coupling so the failure is understood when
    it happens.
    """
    import pathlib
    import re

    writers = []
    for f in pathlib.Path("app").rglob("*.py"):
        src = f.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"^\s*\w+\.episode_ended_at\s*=", src, re.M):
            line = src[: m.start()].count("\n") + 1
            window = "\n".join(src.split("\n")[max(0, line - 6) : line + 2])
            writers.append((str(f), line, ".status" in window))

    assert writers, "no episode_ended_at writers found — has the column moved?"
    missing = [(f, ln) for f, ln, has in writers if not has]
    assert not missing, (
        "these paths end an episode without setting a non-active status; the DB "
        f"constraint will reject them at runtime: {missing}"
    )
