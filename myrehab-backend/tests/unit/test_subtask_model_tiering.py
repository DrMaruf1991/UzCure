"""Non-plan LLM sub-tasks must run on the cheaper LLM_SUBTASK_MODEL tier, not the
Opus plan model (audit E5).

Patient-education, board-prep, support, news, synthetic-case and translation
backfills route through the legacy llm_router. Left unspecified they defaulted to
settings.CLAUDE_MODEL (Opus) and paid its output premium. LLMRouter.generate_subtask
injects settings.LLM_SUBTASK_MODEL in one place; these tests prove the tiering
holds AND that a new sub-task cannot silently regress to raw .generate() (Opus).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.config import Settings
from app.features.plan_generation.infrastructure.anthropic_provider import _COST_TABLE
from app.services.llm_router import LLMRouter

_BACKEND = Path(__file__).resolve().parents[2]

# Modules whose LLM calls are non-plan sub-tasks and MUST use generate_subtask.
_SUBTASK_MODULES = [
    "app/services/clinical_case_generation_service.py",
    "app/services/patient_education_generator.py",
    "app/services/board_prep_generation_service.py",
    "app/services/support_service.py",
    "app/scripts/backfill_education_action_item_translations.py",
    "app/workers/education_news_worker.py",
]

# Matches a raw `.generate(` call but NOT `.generate_subtask(` / `.generate_with_tools(`
# (in those the char after "generate" is "_", not "(").
_RAW_GENERATE = re.compile(r"\.generate\s*\(")


def test_subtask_model_default_is_not_opus():
    """The tier only saves money if it is a cheaper (non-Opus) model."""
    model = Settings.model_fields["LLM_SUBTASK_MODEL"].default
    assert model, "LLM_SUBTASK_MODEL must ship a default"
    assert "opus" not in model.lower(), (
        f"LLM_SUBTASK_MODEL={model!r} is an Opus model — that defeats the sub-task "
        f"cost tier; use Sonnet/Haiku."
    )


def test_subtask_model_is_priced_so_spend_is_tracked():
    """The sub-task model must be in the cost table so its spend is not billed at
    the silent default (audit E1's failure mode, applied to the sub-task tier)."""
    model = Settings.model_fields["LLM_SUBTASK_MODEL"].default
    assert model in _COST_TABLE, (
        f"LLM_SUBTASK_MODEL={model!r} is not priced in anthropic_provider._COST_TABLE"
    )


@pytest.mark.asyncio
async def test_generate_subtask_injects_the_subtask_model():
    from app.core.config import settings

    captured: dict = {}

    class _FakeRouter(LLMRouter):
        def __init__(self):  # skip real provider wiring
            pass

        async def generate(self, *args, **kwargs):
            captured.update(kwargs)
            return "ok"

    r = _FakeRouter()
    await r.generate_subtask(prompt="hi", max_tokens=100)
    assert captured["model_override"] == settings.LLM_SUBTASK_MODEL


@pytest.mark.asyncio
async def test_explicit_model_override_still_wins():
    captured: dict = {}

    class _FakeRouter(LLMRouter):
        def __init__(self):
            pass

        async def generate(self, *args, **kwargs):
            captured.update(kwargs)
            return "ok"

    r = _FakeRouter()
    await r.generate_subtask(prompt="hi", model_override="claude-haiku-4-5")
    assert captured["model_override"] == "claude-haiku-4-5"


def test_subtask_modules_never_call_raw_generate():
    """Drift guard: a sub-task module must use generate_subtask (or
    generate_with_tools), never raw .generate() — else it silently uses the Opus
    plan model."""
    offenders = []
    for rel in _SUBTASK_MODULES:
        src = (_BACKEND / rel).read_text(encoding="utf-8")
        if _RAW_GENERATE.search(src):
            offenders.append(rel)
    assert not offenders, (
        f"these sub-task modules call raw .generate() (Opus tier) instead of "
        f"generate_subtask(): {offenders}"
    )
