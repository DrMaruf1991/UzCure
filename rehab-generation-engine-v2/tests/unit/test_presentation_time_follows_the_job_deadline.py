"""Presentation work is timed by the job's own deadline, not by fixed fractions of it.

Measured on preview 2026-10-07, job 523815fa (uz requested): the retired stage
capped its window at 120 s and gave translation half of it; the translate request
carried deadline_s=57 and was cancelled at 57.5 s although the job had about 80 s
to spare. It also reserved the fidelity check's minimum before the translation
could spend it (MIN_ADAPTER_SECONDS).

Under the three-call contract (owner, 2026-10-09) the only presentation requests
are the doctor-edit refresh's translation and check (presentation_propagation),
timed by the refresh's own deadline (REFRESH_SECONDS from admission). Kept:
the translation gets the refresh's remaining time, not a fraction of it; a
request cut by its deadline is reported as the deadline it ran out of.

REAL DEFECT, reported (the last two tests fail): the translation request is
allowed ALL the remaining time less the finalization reserve
(presentation_propagation._dispatch: deadline_s = deadline - now - reserve), so
the check's minimum is no longer kept back. A translation that runs long is paid
for and its check is then refused (PRESENTATION_REFRESH_NORMALIZATION_BUDGET):
the doctor's edit is presented in no language.
"""
import asyncio
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import presentation_propagation as pp
from app.features.plan_generation.application.dispatch_budget import GENERATION_FINALIZATION_RESERVE_SECONDS
from tests.unit.refresh_double import RefreshDouble

PLAN = {"reassessment": ["Use left arm support on day 18, 2 times. Do not walk alone."]}
REMAINING = 142.0


def _refresh(call, *, seconds=REMAINING, clock=None):
    return asyncio.run(pp.propagate(
        master=p.make_master(PLAN), requested="ru", reuse={}, call=call,
        record=lambda stage, items, response: SimpleNamespace(operation=stage),
        outcome=SimpleNamespace(calls=[]), deadline=(clock or time).monotonic() + seconds))


def test_the_translation_gets_the_refresh_deadline_not_a_fraction_of_it():
    double = RefreshDouble()
    started = time.monotonic()
    views, _, _ = _refresh(double)
    # The deadline is real wall-clock time: on a loaded gate runner ~2 s passed
    # before the request was built (gate full-633b32d-01: 110.06 < 111). Credit
    # the measured elapsed time; a fraction of the budget would still fall far short.
    elapsed = time.monotonic() - started
    translate = next(r for r in double.requests if r.tool_name == p.TRANSLATE_STAGE)
    floor = REMAINING - GENERATION_FINALIZATION_RESERVE_SECONDS - p.MIN_ADAPTER_SECONDS
    assert translate.deadline_s >= floor - elapsed - 1.0, (translate.deadline_s, elapsed)
    assert views["presentations"]["ru"]["state"] == "READY"


def test_a_translation_cut_by_its_deadline_is_reported_as_the_deadline_it_ran_out_of():
    async def call(request):
        raise TimeoutError

    with pytest.raises(pp.PropagationRefused) as refused:
        _refresh(call)
    assert refused.value.code == "PRESENTATION_REFRESH_EXPIRED"


# ── the check's time is kept back before the translation spends it: LOST ─────


def test_the_translation_deadline_keeps_the_checks_minimum_back():
    double = RefreshDouble()
    _refresh(double)
    translate = next(r for r in double.requests if r.tool_name == p.TRANSLATE_STAGE)
    assert translate.deadline_s + p.MIN_ADAPTER_SECONDS + GENERATION_FINALIZATION_RESERVE_SECONDS <= REMAINING + 1.0, \
        f"translation may run {translate.deadline_s:.1f} s of {REMAINING} s, leaving the check less than its minimum"


def test_a_translation_that_uses_its_whole_deadline_still_leaves_its_check_time(monkeypatch):
    class Clock:
        now = 1000.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(pp, "time", SimpleNamespace(monotonic=clock.monotonic))
    double = RefreshDouble()

    async def call(request):
        if request.tool_name == p.TRANSLATE_STAGE:
            clock.now += request.deadline_s - 0.5  # finished inside its own deadline
        return await double(request)

    views, _, _ = _refresh(call, clock=clock)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert views["presentations"]["ru"]["state"] == "READY"
