"""A presentation request is bought only when the check that must follow it can be bought too.

Preview 2026-10-07 (d37a833): the retired stage's repair rounds were gated by a
fixed floor and refused small repairs that fit, or bought ones whose re-check
could not follow. Under the three-call contract (owner, 2026-10-09) there is no
repair round; the doctor-edit refresh (presentation_propagation) is one
translation request and one check. Its rule: the refresh starts only when the
time left funds both requests (2 x MIN_ADAPTER_SECONDS) plus the finalization
reserve - otherwise it is refused before any request, nothing is spent and no
language is shown unchecked - and a check that can no longer be funded refuses
the refresh rather than presenting an unchecked translation.
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import presentation_propagation as pp
from app.features.plan_generation.application.dispatch_budget import GENERATION_FINALIZATION_RESERVE_SECONDS
from tests.unit.refresh_double import RefreshDouble

PLAN = {"reassessment": ["Walk 20 metres twice a day.", "Rise from a firm chair 5 times.",
                         "Climb 10 stairs holding the rail.", "Stand on one leg for 10 seconds."]}
FLOOR = 2 * p.MIN_ADAPTER_SECONDS + GENERATION_FINALIZATION_RESERVE_SECONDS


class Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


def _run(monkeypatch, *, translate_s, check_s, budget_s, double=None):
    clock = Clock()
    monkeypatch.setattr(pp, "time", SimpleNamespace(monotonic=clock.monotonic))
    double = double if double is not None else RefreshDouble()

    async def call(request):
        clock.now += translate_s if request.tool_name == p.TRANSLATE_STAGE else check_s
        return await double(request)

    views, _, _ = asyncio.run(pp.propagate(
        master=p.make_master(PLAN), requested="uz", reuse={}, call=call,
        record=lambda stage, items, response: SimpleNamespace(operation=stage),
        outcome=SimpleNamespace(calls=[]), deadline=clock.now + budget_s))
    return views, double


def test_a_refresh_whose_two_requests_fit_the_time_left_is_bought(monkeypatch):
    views, double = _run(monkeypatch, translate_s=1.0, check_s=2.0, budget_s=FLOOR)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert all(views["presentations"][lang]["state"] == "READY" for lang in p.LANGUAGES)


def test_a_refresh_that_cannot_fund_both_requests_is_refused_before_any_request(monkeypatch):
    double = RefreshDouble()
    with pytest.raises(pp.PropagationRefused) as refused:
        _run(monkeypatch, translate_s=1.0, check_s=2.0, budget_s=FLOOR - 0.5, double=double)
    assert refused.value.code == "PRESENTATION_REFRESH_NORMALIZATION_BUDGET"
    assert double.requests == []


def test_a_check_that_can_no_longer_be_funded_refuses_the_refresh_never_an_unchecked_language(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(pp, "time", SimpleNamespace(monotonic=clock.monotonic))
    double = RefreshDouble()

    async def call(request):
        # The translation took all but 1 s of the time left.
        clock.now = deadline - GENERATION_FINALIZATION_RESERVE_SECONDS - 1.0
        return await double(request)

    deadline = clock.now + 200.0
    with pytest.raises(pp.PropagationRefused) as refused:
        asyncio.run(pp.propagate(master=p.make_master(PLAN), requested="uz", reuse={}, call=call,
                                 record=lambda *args: SimpleNamespace(), outcome=SimpleNamespace(calls=[]),
                                 deadline=deadline))
    assert refused.value.code == "PRESENTATION_REFRESH_NORMALIZATION_BUDGET"
    assert double.stages() == [p.TRANSLATE_STAGE]
