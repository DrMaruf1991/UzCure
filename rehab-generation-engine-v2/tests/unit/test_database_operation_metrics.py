"""SQL timing attribution must not retain statements or bind values."""

import asyncio
import json
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError


def test_queries_and_errors_are_attributed_without_statement_or_parameters():
    from app.core.database_metrics import (
        DatabaseMetrics,
        metrics_scope,
        install_query_metrics,
        InstrumentedQueuePool,
    )

    engine = create_engine("sqlite://", poolclass=InstrumentedQueuePool)
    install_query_metrics(engine)
    install_query_metrics(engine)  # installation cannot double-count
    metrics = DatabaseMetrics()
    with metrics_scope(metrics):
        with engine.connect() as db:
            db.execute(text("SELECT :secret"), {"secret": "PATIENT_SENTINEL"})
            with pytest.raises(OperationalError):
                db.execute(text("SELECT * FROM ABSENT_SENTINEL"))
    observed = metrics.snapshot()
    assert observed["query_count"] == 2 and observed["query_error_count"] == 1
    assert observed["acquisition_count"] == 1
    assert "SENTINEL" not in json.dumps(observed)
    assert observed["query_seconds"] >= 0
    engine.dispose()


def test_pool_timeout_is_counted_and_different_contexts_do_not_mix():
    from app.core.database_metrics import DatabaseMetrics, metrics_scope, InstrumentedQueuePool
    from sqlalchemy.exc import TimeoutError

    engine = create_engine(
        "sqlite://", poolclass=InstrumentedQueuePool, pool_size=1, max_overflow=0, pool_timeout=0.01
    )
    first, second = DatabaseMetrics(), DatabaseMetrics()
    with metrics_scope(first):
        held = engine.connect()
    with metrics_scope(second):
        with pytest.raises(TimeoutError):
            engine.connect()
    held.close()
    assert first.snapshot()["acquisition_count"] == 1
    result = second.snapshot()
    assert result["acquisition_count"] == 1 and result["acquisition_error_count"] == 1
    assert result["acquisition_seconds"] >= 0.005
    assert sum(result["acquisition_histogram"]) == 1
    engine.dispose()


async def test_job_metrics_follow_db_thread_context_but_not_sibling_jobs():
    from app.core.database_metrics import DatabaseMetrics, metrics_scope, current_metrics
    from app.core.db_thread import db_in_thread

    async def job(count):
        metrics = DatabaseMetrics()
        with metrics_scope(metrics):
            await asyncio.gather(
                *(
                    db_in_thread(lambda: current_metrics().query_finished(0.01, False))
                    for _ in range(count)
                )
            )
        return metrics.snapshot()

    one, two = await asyncio.gather(job(3), job(7))
    assert one["query_count"] == 3 and two["query_count"] == 7
