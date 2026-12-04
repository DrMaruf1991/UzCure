"""Recurrence guards for the R14 port (2026-10-09).

R14 made the wire budget one ledger of two tables: a job's model calls
(plan_generation_calls) AND its query embeddings (retrieval_embedding_calls).
Fixture schemas built from plan_generation_calls alone then lacked the second
table: reserve_wire_budget raised "no such table", which failed the call-ledger
and spend-priority tests and, where a test awaited a provider double that the
failing reservation never reached, hung the run for ever. Two guards:

* the fixture schema closure holds the whole ledger, and a budget reservation
  on a schema built from plan_generation_calls alone succeeds;
* no test awaits a provider double's event without bounding it by the task
  it races (tests.support.reached) or a timeout.
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.plan_generation_call import PlanGenerationCall
from tests.fixture_schema import create_tables, fk_closure

ROOT = Path(__file__).resolve().parents[1]


def test_the_closure_of_the_call_ledger_holds_the_embedding_ledger():
    names = {table.name for table in fk_closure(PlanGenerationCall)}
    assert {"plan_generation_calls", "retrieval_embedding_calls"} <= names


def test_the_budget_reads_both_ledger_tables_on_a_schema_built_from_the_call_ledger_alone(tmp_path):
    """The wire budget's embedding half (wire_spend_budget._embedding_spend) runs
    on the schema a fixture builds from plan_generation_calls alone."""
    from decimal import Decimal

    from app.features.plan_generation.infrastructure.wire_spend_budget import _embedding_spend

    engine = create_engine("sqlite:///" + str(tmp_path / "ledger.db"))
    create_tables(engine, PlanGenerationCall)
    try:
        with sessionmaker(bind=engine)() as db:
            assert _embedding_spend(db, {"job_id": "ledger-closure-job"}) == Decimal(0)
    finally:
        engine.dispose()


_UNBOUNDED = re.compile(r"^\s*await\s+(?:\w+\.)?entered\.wait\(\)\s*$", re.M)


def test_no_test_awaits_a_provider_double_without_a_bound():
    offenders = [str(path.relative_to(ROOT.parent)) for path in ROOT.rglob("test_*.py")
                 if _UNBOUNDED.search(path.read_text(encoding="utf-8", errors="replace"))]
    assert offenders == [], "use tests.support.reached(event, task) or asyncio.wait_for: " + ", ".join(offenders)
