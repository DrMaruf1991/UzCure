"""A downgrade must preserve the persisted strategy of every recorded job."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _revision():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1225_generation_strategy_identity.py"
    spec = importlib.util.spec_from_file_location("_strategy_identity_downgrade", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _database(connection, values):
    connection.execute(sa.text("CREATE TABLE plan_generation_jobs (id INTEGER PRIMARY KEY, generation_strategy VARCHAR(32))"))
    connection.execute(sa.text("CREATE INDEX ix_plan_generation_jobs_generation_strategy ON plan_generation_jobs (generation_strategy)"))
    for value in values:
        connection.execute(sa.text("INSERT INTO plan_generation_jobs (generation_strategy) VALUES (:value)"), {"value": value})


@pytest.mark.parametrize("strategy", ["single_llm", "three_stage", ""])
def test_downgrade_refuses_before_erasing_any_recorded_strategy(strategy):
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _database(connection, [strategy])
        with Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match="strategy.*preserv"):
                _revision().downgrade()
        assert connection.execute(sa.text("SELECT generation_strategy FROM plan_generation_jobs")).scalar_one() == strategy
        assert {row["name"] for row in sa.inspect(connection).get_indexes("plan_generation_jobs")} == {"ix_plan_generation_jobs_generation_strategy"}
    engine.dispose()


@pytest.mark.parametrize("values", [[], [None, None]])
def test_downgrade_permits_only_empty_or_null_historical_strategy_records(values):
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _database(connection, values)
        with Operations.context(MigrationContext.configure(connection)):
            _revision().downgrade()
        assert [row["name"] for row in sa.inspect(connection).get_columns("plan_generation_jobs")] == ["id"]
        assert connection.execute(sa.text("SELECT count(*) FROM plan_generation_jobs")).scalar_one() == len(values)
    engine.dispose()
