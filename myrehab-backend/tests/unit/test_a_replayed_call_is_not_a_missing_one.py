"""A layer that was replayed cost no dispatch, and the budget must know it.

FOUND BY ASSERTION ON THE DEPLOYED SYSTEM, not by eye. Staging job f450ac90
(Uzbek, build 4048f16, 2026-09-07, `attempt_count = 2`) reported:

    call_budget.unexplained = -4

A NEGATIVE residue: the run said it made four FEWER provider calls than its own
accounting expected. `unexplained` is the number the operator reads to know
whether anything ran that nobody accounted for, and a negative value is that
number telling you it is broken.

THE ROOT IS ONE SCOPE COMPARED AGAINST ANOTHER. `actual` is
`outcome.physical_calls`, which excludes replayed calls — durable recovery
replays a completed layer from its checkpoint without dispatching it again.
`expected` counted the same replayed calls as work that had to be paid for,
because it is built from `outcome.calls`, which includes them. Every job that a
second worker picked up therefore reported a deficit exactly equal to the number
of layers it did NOT have to buy again — which is the recovery working, reported
as a fault.

The same job also carries the other half of that scope confusion: the durable
ledger records `assess.aborted_calls = 1` from the FIRST execution attempt,
while `safety.aborted_attempts` is empty, because that list is built from this
attempt's slice of the ledger. Both accounts are correct about their own scope
and were compared as though they shared one.

`call_budget` itself was removed in P1-T15 (§8.3): `generation_condition` is
the one durable call view. What stays pinned here is `replayed_calls`.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from tests.unit.outcome_double import outcome_double, three_layer_calls


def _replayed(call):
    """The real dataclass, with the flag durable recovery sets on a checkpoint
    replay. `physical_calls` is a property that reads it; nothing fakes it."""
    from dataclasses import replace

    return replace(call, replayed=True)


def test_the_replays_are_named_so_a_cheap_run_can_be_told_from_a_short_one():
    calls = three_layer_calls()
    calls[0] = _replayed(calls[0])
    meta = candidate_safety_meta(
        outcome_double(calls, physical_call_accounting={"physical_calls": 2})
    )
    assert meta["replayed_calls"] == 1
