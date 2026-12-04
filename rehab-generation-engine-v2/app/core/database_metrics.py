"""Bounded numeric database measurements, with no SQL or bind-value retention.

Acquisition includes queue wait, connection creation and checkout validation. It
must not be described as pure pool queue time. Operation scopes follow contextvars
through db_in_thread; concurrent jobs never share their aggregate.
"""

from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import logging
from threading import Lock
from time import perf_counter
from sqlalchemy import event
from sqlalchemy.pool import QueuePool

logger = logging.getLogger(__name__)
BUCKET_SECONDS = (0.001, 0.01, 0.1, 1.0, 5.0, 30.0)
_ACTIVE = ContextVar("database_operation_metrics", default=None)


class DatabaseMetrics:
    def __init__(self):
        self._lock = Lock()
        self._query_count = self._query_errors = self._acquisitions = self._acquisition_errors = 0
        self._query_seconds = self._acquisition_seconds = self._acquisition_max = 0.0
        self._buckets = [0] * (len(BUCKET_SECONDS) + 1)

    def query_finished(self, seconds, failed):
        with self._lock:
            self._query_count += 1
            self._query_errors += int(failed)
            self._query_seconds += max(0.0, seconds)

    def acquisition_finished(self, seconds, failed):
        elapsed = max(0.0, seconds)
        with self._lock:
            self._acquisitions += 1
            self._acquisition_errors += int(failed)
            self._acquisition_seconds += elapsed
            self._acquisition_max = max(self._acquisition_max, elapsed)
            bucket = next(
                (i for i, limit in enumerate(BUCKET_SECONDS) if elapsed <= limit),
                len(BUCKET_SECONDS),
            )
            self._buckets[bucket] += 1

    def snapshot(self):
        with self._lock:
            return {
                "query_count": self._query_count,
                "query_error_count": self._query_errors,
                "query_seconds": round(self._query_seconds, 6),
                "acquisition_count": self._acquisitions,
                "acquisition_error_count": self._acquisition_errors,
                "acquisition_seconds": round(self._acquisition_seconds, 6),
                "acquisition_max_seconds": round(self._acquisition_max, 6),
                "acquisition_bucket_upper_seconds": [*BUCKET_SECONDS, None],
                "acquisition_histogram": list(self._buckets),
            }


def current_metrics():
    return _ACTIVE.get()


@contextmanager
def metrics_scope(metrics):
    token = _ACTIVE.set(metrics)
    try:
        yield metrics
    finally:
        _ACTIVE.reset(token)


class InstrumentedQueuePool(QueuePool):
    def __init__(self, *args, **kwargs):
        self.acquisition_metrics = DatabaseMetrics()
        super().__init__(*args, **kwargs)

    def connect(self):
        started = perf_counter()
        failed = True
        try:
            result = super().connect()
            failed = False
            return result
        finally:
            elapsed = perf_counter() - started
            self.acquisition_metrics.acquisition_finished(elapsed, failed)
            active = current_metrics()
            if active is not None:
                active.acquisition_finished(elapsed, failed)


def install_query_metrics(engine):
    if getattr(engine, "_operation_metrics_installed", False):
        return
    engine._operation_metrics_installed = True

    def before(conn, cursor, statement, parameters, context, executemany):
        active = current_metrics()
        if active is not None:
            context._operation_metric = (active, perf_counter())

    def complete(context, failed):
        recorded = getattr(context, "_operation_metric", None)
        if recorded is not None:
            context._operation_metric = None
            active, started = recorded
            active.query_finished(perf_counter() - started, failed)

    def after(conn, cursor, statement, parameters, context, executemany):
        complete(context, False)

    def error(exception_context):
        complete(exception_context.execution_context, True)

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    event.listen(engine, "handle_error", error)


def observe_database_operation(operation):
    """Aggregate one worker invocation; log numeric data even on cancellation."""

    def decorate(fn):
        @wraps(fn)
        async def wrapped(*args, **kwargs):
            metrics = DatabaseMetrics()
            with metrics_scope(metrics):
                try:
                    return await fn(*args, **kwargs)
                finally:
                    logger.info(
                        "database_operation_metrics operation=%s operation_id=%s metrics=%s",
                        operation,
                        kwargs.get("job_id")
                        or kwargs.get("operation_id")
                        or (args[0] if args else None),
                        metrics.snapshot(),
                    )

        return wrapped

    return decorate
