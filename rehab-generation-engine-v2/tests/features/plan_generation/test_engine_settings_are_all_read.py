"""Every engine setting an operator can set is read, and a misspelt one is
reported (ledger RC-4, C8-6, OM-21, H2-4.2, H1-N11).

LLM_MAX_RETRIES and its two backoff siblings were declared and read by nothing.
The retry and spend bounds are read straight from the environment, so a
misspelt name silently applied the default.
"""

from __future__ import annotations

import logging
import pathlib
import re

from app.core.config import Settings
from app.features.plan_generation import settings as plan_settings


def test_no_declared_retry_setting_is_left_unread():
    for name in ("LLM_MAX_RETRIES", "LLM_RETRY_BACKOFF_BASE", "LLM_RETRY_BACKOFF_MULTIPLIER"):
        assert name not in Settings.model_fields, f"{name} is declared and read by nothing"


def test_a_misspelt_engine_setting_is_reported_at_load(monkeypatch, caplog):
    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_UDS", "1")
    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_USD", "5")
    unknown = plan_settings.unknown_engine_environment_names()
    assert "PLAN_GENERATION_MAX_COST_UDS" in unknown
    assert "PLAN_GENERATION_MAX_COST_USD" not in unknown
    caplog.set_level(logging.ERROR)
    plan_settings.get_plan_v2_settings.cache_clear()
    try:
        plan_settings.get_plan_v2_settings()
    finally:
        plan_settings.get_plan_v2_settings.cache_clear()
    assert "PLAN_GENERATION_MAX_COST_UDS" in caplog.text


def test_every_direct_environment_read_is_listed():
    """The list cannot rot: a new os.getenv of an engine name must be added."""
    root = pathlib.Path(plan_settings.__file__).resolve().parents[2]
    pattern = re.compile(r"""os\.(?:getenv|environ\.get)\(\s*["']((?:PLAN_V2_|PLAN_V3_|PLAN_GENERATION_)[A-Z0-9_]+)""")
    read = set()
    for path in root.rglob("*.py"):
        read |= set(pattern.findall(path.read_text(encoding="utf-8")))
    read |= {"PLAN_GENERATION_MAX_INFLIGHT_PER_CLINIC"}  # read via a module constant
    known = set(plan_settings.PlanV2Settings.model_fields) | set(Settings.model_fields)
    assert read - known <= plan_settings.DIRECT_ENVIRONMENT_NAMES, read - known - plan_settings.DIRECT_ENVIRONMENT_NAMES
