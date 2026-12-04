"""PostgreSQL aborting a transaction to break a deadlock must not lose a plan.

A grep for `40P01`, `DeadlockDetected` and "deadlock" across the whole
application returned one unrelated comment: there was no handling anywhere.
Under concurrent approvals for overlapping patients -- several doctors, several
clinics, one Monday morning -- PostgreSQL picks a victim and aborts it. The
victim surfaced to the doctor as a failed approval of work that was completely
valid and would have succeeded on a second attempt milliseconds later.

Retrying is correct HERE and not in general: `_write_sync` is all-or-nothing, so
an aborted attempt persisted nothing. These tests pin both halves -- a deadlock
retries, and anything else does not, because retrying a genuine constraint
violation would turn a real defect into an intermittent one.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.db_retry import is_deadlock, retry_on_deadlock


class _PgError(Exception):
    def __init__(self, sqlstate: str, msg: str = "boom"):
        super().__init__(msg)
        self.pgcode = sqlstate


def test_a_deadlock_is_recognised_by_its_sqlstate_not_its_wording():
    """lc_messages localises the text; the code is stable."""
    wrapped = OperationalError("stmt", {}, _PgError("40P01", "IjaMlangan holat"))
    assert is_deadlock(wrapped) is True


def test_a_serialization_failure_is_treated_the_same():
    assert is_deadlock(OperationalError("stmt", {}, _PgError("40001"))) is True


def test_an_ordinary_constraint_violation_is_not_a_deadlock():
    assert is_deadlock(IntegrityError("stmt", {}, _PgError("23505"))) is False


def test_a_deadlocked_write_is_retried_and_succeeds():
    calls = {"n": 0}
    rolled_back = {"n": 0}

    def _op():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("stmt", {}, _PgError("40P01"))
        return "plan-written"

    out = retry_on_deadlock(
        _op, label="t", on_retry=lambda: rolled_back.__setitem__("n", rolled_back["n"] + 1)
    )
    assert out == "plan-written"
    assert calls["n"] == 2
    assert rolled_back["n"] == 1, "the session must be reset before the retry"


def test_a_constraint_violation_is_never_retried():
    """Retrying a real defect would make it look intermittent."""
    calls = {"n": 0}

    def _op():
        calls["n"] += 1
        raise IntegrityError("stmt", {}, _PgError("23505"))

    with pytest.raises(IntegrityError):
        retry_on_deadlock(_op, label="t")
    assert calls["n"] == 1


def test_a_persistent_deadlock_still_surfaces():
    """Retries are bounded; the doctor must not wait forever on a wedged pair."""
    calls = {"n": 0}

    def _op():
        calls["n"] += 1
        raise OperationalError("stmt", {}, _PgError("40P01"))

    with pytest.raises(OperationalError):
        retry_on_deadlock(_op, label="t", attempts=3)
    assert calls["n"] == 3


def test_the_approval_write_actually_uses_it():
    """The helper existing is not the same as the write path using it."""
    import inspect

    from app.features.plan_generation.infrastructure import plan_writer

    src = inspect.getsource(plan_writer.SqlPlanWriter.write_approved_plan)
    assert "retry_on_deadlock" in src
    assert "on_retry=self._db.rollback" in src, (
        "a retry that reuses a poisoned session just fails again"
    )
