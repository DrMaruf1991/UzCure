"""Only a request that may have reached the provider consumes its stage.

Stage run 4180848 (2026-10-09): a reclaim after the first attempt died between
its ledger row and its wire reservation was refused "assess_patient_context has
made its one call" - a call that was never sent consumed ASSESS forever, so the
job could never assess. The proof of "never sent" is the absent wire
reservation: the only paid adapter reserves before it opens the stream, and a
reservation refuses any row whose attempt is not the current one.
"""
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES
from app.features.plan_generation.infrastructure.call_recorder import _possibly_sent

RESERVED = {"budget_reservation": {"nonce": "n", "cost_usd": "0.10"}}


def row(outcome, attempt_no, observation=None, token="leaf"):
    # The recording leaf writes every row with a reservation_token; a row
    # without one predates the wire budget.
    return SimpleNamespace(outcome=outcome, attempt_no=attempt_no, provider_observation_json=observation,
                           reservation_token=token)


def test_an_earlier_attempts_unreserved_pending_row_was_never_sent():
    assert _possibly_sent(row("pending", 1), attempt_no=2) is False


def test_an_earlier_attempts_reserved_pending_row_may_have_been_sent():
    # Reserved, then the process died: ambiguous, possibly billed - it counts.
    assert _possibly_sent(row("pending", 1, RESERVED), attempt_no=2) is True


def test_the_current_attempts_unreserved_pending_row_still_counts():
    # It may be in flight right now; a concurrent second request of the stage
    # must stay refused.
    assert _possibly_sent(row("pending", 2), attempt_no=2) is True


@pytest.mark.parametrize("outcome", sorted(NEVER_SENT_OUTCOMES))
def test_a_row_refused_before_the_wire_was_never_sent(outcome):
    assert _possibly_sent(row(outcome, 1), attempt_no=1) is False


@pytest.mark.parametrize("outcome", ["completed", "timeout", "provider_error", "rejected_output", "cancelled"])
def test_every_settled_row_of_any_attempt_counts(outcome):
    assert _possibly_sent(row(outcome, 1), attempt_no=2) is True


def test_without_a_known_attempt_every_pending_row_counts():
    assert _possibly_sent(row("pending", 1), attempt_no=None) is True


def test_a_row_from_before_the_wire_budget_is_never_proven_unsent():
    """No reservation_token: written before reservations existed, so the absent
    reservation proves nothing (wire_spend_budget holds the same)."""
    assert _possibly_sent(row("pending", 1, token=None), attempt_no=2) is True


def test_every_counter_reads_the_one_predicate():
    """The recorder, the worker's prior-call count and the unresolved-dispatch
    disclosure disagreed about one row (fork A): the recorder re-bought AUTHOR,
    the worker still counted the dead row and refused VERIFY."""
    import inspect

    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.infrastructure import unresolved_dispatch
    from app.features.plan_generation.jobs import worker

    assert _possibly_sent(row("pending", 1), 2) is call_ledger.possibly_sent(row("pending", 1), 2)
    assert "possibly_sent(" in inspect.getsource(worker._prior_physical_calls)
    assert "possibly_sent(" in inspect.getsource(unresolved_dispatch)
