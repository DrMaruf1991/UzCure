"""SILENT-2: an engine setting nothing reads is configuration that lies.

Root: PlanV2Settings declared PLAN_V2_THINKING_ENABLED ("Always on in
production for deliberate clinical reasoning") and
PLAN_V2_THINKING_BUDGET_TOKENS, and no code read either: there is no
Anthropic adapter in this engine, and the OpenAI adapter takes its reasoning
effort from the per-call budget (candidate_budget.thinking_effort). An operator
reading /health or the settings saw extended thinking "on" while the running
system did something else.

Class guard: every PlanV2Settings field is read by engine code outside
settings.py, or is named here as read by the host application.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Read by the host application (app/main.py lifespan), which v2 overlays: the
# startup preflight switch and its timeout (host-integration/README.md).
HOST_READ = frozenset({"PLAN_V2_STARTUP_PREFLIGHT", "PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS"})


def _engine_sources() -> str:
    settings = ROOT / "app" / "features" / "plan_generation" / "settings.py"
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "app").rglob("*.py")
        if path != settings
    )


def test_every_engine_setting_has_a_reader():
    from app.features.plan_generation.settings import PlanV2Settings

    sources = _engine_sources()
    unread = sorted(
        name for name in PlanV2Settings.model_fields
        if name not in HOST_READ and not re.search(rf"\b{name}\b", sources)
    )
    assert unread == [], f"settings no engine code reads: {unread}"


def test_the_host_read_settings_are_still_declared():
    from app.features.plan_generation.settings import PlanV2Settings

    assert HOST_READ <= set(PlanV2Settings.model_fields)
