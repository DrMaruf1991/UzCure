"""The outbox must report its own condition.

SMS failed 95% for eleven days and /health said nothing. These pin the
thresholds so the signal cannot regress to silence.
"""

from __future__ import annotations

from app.core.sms_outbox_health import DEAD_LETTER_THRESHOLD, MIN_ATTEMPTS, audit


class _Row:
    def __init__(self, attempted, dead, sent, pending):
        self.attempted, self.dead, self.sent, self.pending = attempted, dead, sent, pending
        self.e, self.n = "template validation failed", dead


class _DB:
    def __init__(self, row):
        self._row = row

    def execute(self, *_a, **_k):
        row = self._row

        class _R:
            def first(self_inner):
                return row

        return _R()


def test_the_production_failure_would_have_been_reported():
    """148 dead / 8 sent — the state that ran silently for eleven days."""
    out = audit(_DB(_Row(156, 148, 8, 0)))
    assert out["ok"] is False
    assert out["dead_letter_rate"] > DEAD_LETTER_THRESHOLD
    assert out["top_error"]


def test_a_healthy_outbox_is_ok():
    assert audit(_DB(_Row(50, 1, 49, 0)))["ok"] is True


def test_too_few_attempts_is_not_an_outage():
    """2 failures out of 2 is noise; a threshold that fires on it gets ignored."""
    assert audit(_DB(_Row(2, 2, 0, 0)))["ok"] is True
    assert MIN_ATTEMPTS >= 5


def test_pending_messages_are_not_counted_as_success():
    """A growing backlog must not read as health."""
    out = audit(_DB(_Row(100, 0, 0, 100)))
    assert out["pending"] == 100
    assert out["dead_letter_rate"] == 0.0


def test_an_unavailable_database_reports_unknown_not_ok():
    class _Boom:
        def execute(self, *_a, **_k):
            raise RuntimeError("db down")

    out = audit(_Boom())
    assert out["ok"] is None


def test_health_actually_registers_it():
    """A correct probe nobody calls is the failure this whole thing is about."""
    import inspect

    from app import main

    src = inspect.getsource(main)
    assert '"sms_outbox": _sms_outbox_condition()' in src
