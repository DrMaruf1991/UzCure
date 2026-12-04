"""RC-033: an ORM daily log is stamped with its patient's clinic, never clinic 1."""

from __future__ import annotations

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.daily_log import DailyLog


@pytest.fixture
def Session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    from tests.fixture_schema import copy_tables, sqlite_portable

    # A two-column stand-in for patients; the shared builder reuses it and closes over every other FK target.
    metadata = MetaData()
    Table("patients", metadata, Column("id", Integer, primary_key=True), Column("clinic_id", Integer))
    sqlite_portable(copy_tables(metadata, DailyLog.__table__))
    metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text("INSERT INTO patients (id, clinic_id) VALUES (1, 7), (2, NULL)"))
    yield sessionmaker(bind=engine)
    engine.dispose()


def test_the_log_carries_its_patients_clinic(Session):
    with Session() as db:
        log = DailyLog(patient_id=1, clinic_id=1)  # a wrong clinic named by a writer is replaced
        db.add(log)
        db.commit()
        assert db.execute(text("SELECT clinic_id FROM daily_logs WHERE id = :i"), {"i": log.id}).scalar() == 7


def test_a_patient_without_a_clinic_is_refused_not_guessed(Session):
    with Session() as db:
        db.add(DailyLog(patient_id=2))
        with pytest.raises(ValueError):
            db.commit()
