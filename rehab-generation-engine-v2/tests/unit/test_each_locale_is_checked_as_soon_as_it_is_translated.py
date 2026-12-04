"""No language waits on another's request, and a cancelled refresh leaves no orphan.

Preview 2026-10-07 (98446f1): each chunk's three-locale check waited for the
slowest translation (uz-cyrl, 21-25 s); two of four complex plans reached the
240 s deadline in that wait and delivered no language. Under the three-call
contract (owner, 2026-10-09) a generation makes no presentation request at all:
every language is derived at once from AUTHOR's texts and VERIFY's verdict,
which judged every language in its one call. A doctor-edit refresh is one
translation request covering every language, then one check of all of them -
nothing is sequenced per language. A refresh cancelled mid-flight raises its
cancellation and sends nothing afterwards.
"""
import asyncio
import inspect
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.presentation_propagation import propagate
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed, refresh

PLAN = {"reassessment": ["Walk 20 metres twice a day.", "Rise from a firm chair 5 times."]}


def test_generation_derives_every_language_at_once_without_any_request():
    assert not inspect.iscoroutinefunction(p.derive_presentations)
    master = p.make_master(PLAN)
    pairs = author_pairs(master)
    views = p.derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=confirmed(pairs))
    assert all(views["presentations"][lang]["state"] == "READY" for lang in p.LANGUAGES)


def test_a_refresh_translates_every_language_in_one_request_and_checks_them_in_one():
    double = RefreshDouble()
    views, _, _, _ = refresh(p.make_master(PLAN), double)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert {lang for texts in double.checked().values() for lang in texts} == set(p.LANGUAGES[1:])
    assert all(views["presentations"][lang]["state"] == "READY" for lang in p.LANGUAGES)


def test_a_cancelled_refresh_leaves_no_request_finishing_after_it():
    double = RefreshDouble(delay=0.2)

    async def run():
        task = asyncio.create_task(propagate(
            master=p.make_master(PLAN), requested="ru", reuse={}, call=double,
            record=lambda stage, items, response: SimpleNamespace(operation=stage),
            outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200.0))
        # The translation is on the wire, then the worker stops.
        await asyncio.wait_for(_until(lambda: double.requests), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        stopped = (len(double.requests), list(double.events))
        # Longer than the translation: a flow still running would answer or check now.
        await asyncio.sleep(0.4)
        return stopped

    (sent, events) = asyncio.run(run())
    assert sent == 1 and events == []
    assert double.stages() == [p.TRANSLATE_STAGE] and double.events == []


async def _until(condition):
    while not condition():
        await asyncio.sleep(0.005)
