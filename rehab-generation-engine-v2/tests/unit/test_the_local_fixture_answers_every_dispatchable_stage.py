"""LLM_FIXTURE_MODE answers every stage the engine can dispatch.

The release gates, local runs and fixture-mode tests all reach FixtureLLMProvider. It
answers only the stages in _CANDIDATE_ANSWERS and raises for any other. Twice a new
stage shipped without an answer: the bounded recheck (C4-8), then the two presentation
operations of the English master. Measured 2026-10-07 in the failure-injection gate:
every job ended with a failed translate_plan_presentations call (RuntimeError "local
fixture has no answer"), so one injected timeout read as failed_paid_calls:2.
Those two stages are now the doctor-edit refresh's (presentation_propagation).
"""
import asyncio
import time
from types import SimpleNamespace

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.generation_condition import STAGE_OWNER
from app.features.plan_generation.application.presentation_propagation import propagate
from app.features.plan_generation.infrastructure.fixture_provider import _CANDIDATE_ANSWERS, FixtureLLMProvider, in_script
from tests.unit.test_plan_presentations import PLAN


def test_every_stage_the_condition_owns_has_a_local_answer():
    """Every stage that can still be reserved; the retired gap continuation is
    only read from old rows and has nothing left to answer it (N1)."""
    from app.features.plan_generation.application.generation_condition import RETIRED_GAP_CONTINUATION_STAGE

    dispatchable = set(STAGE_OWNER) - {RETIRED_GAP_CONTINUATION_STAGE}
    assert dispatchable <= set(_CANDIDATE_ANSWERS), sorted(dispatchable - set(_CANDIDATE_ANSWERS))
    assert RETIRED_GAP_CONTINUATION_STAGE not in _CANDIDATE_ANSWERS


def test_the_local_fixture_completes_the_presentation_operations():
    """The two presentation stages are now sent only by the doctor-edit refresh
    (presentation_propagation): one translation and one check keyed by sentence
    id. The fixture answers both in that format (red before ae65cca: "'e0' is not
    a valid PlanLanguage")."""
    master = p.make_master(PLAN, ())
    provider = FixtureLLMProvider()
    views, _, _ = asyncio.run(propagate(
        master=master, requested="uz", reuse={}, call=provider.call_with_tool,
        record=lambda stage, index, response: SimpleNamespace(replayed=False, operation=stage),
        outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200.0))
    assert [c["stage"] for c in provider.calls] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert all(text.startswith(in_script(f"[{lang} fixture] ", lang)) for text in row["text_by_path"].values())
    assert views["displayed_language"] == "uz"
