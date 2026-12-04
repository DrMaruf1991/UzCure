from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from tests.fixture_schema import create_tables


@pytest.fixture
def factory(monkeypatch):
    """An in-memory job, call and event ledger that the checkpoint's own
    sessions share (they open `database.SessionLocal`)."""
    from app.db import database
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.notification import Notification

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEvent.__table__,
            # The job's own notices: a succeeded, failed, cancelled or
            # rejected job writes or closes them in its transaction.
            Notification.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    yield factory
    engine.dispose()
