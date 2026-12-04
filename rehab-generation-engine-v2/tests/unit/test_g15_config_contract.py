"""G1.5 — configuration contract (audit G, 2026-09-03).

Each test pins one proven runtime defect to the code that now refuses it:
D1 dead provider rows admitted to the chain; D4 `max_tokens` sent to gpt-5.x;
D8 unresolved Key Vault references accepted as secrets; D9 staging telemetry
indistinguishable from production; D10 exporter self-logging; pricing silently
defaulted for the authoring model. Nothing here touches the network.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from app.core import config_contract as cc
from app.features.plan_generation.infrastructure import llm_factory
from app.features.plan_generation.infrastructure.openai_provider import (
    pricing_coverage,
    routing_models,
)

REPO = Path(__file__).resolve().parents[2]


# ── D1: a row whose own preflight failed deterministically is not in the chain ──
def test_a_deterministic_preflight_failure_excludes_the_same_configuration_after_ttl():
    rows = [
        ("openai", "gpt-5.5"),
        ("anthropic", "claude-opus-4-8"),
        ("gemini", "gemini-pro-latest"),
    ]
    status = {
        "openai": {"model": "gpt-5.5", "ok": True, "transient": False, "at": 1000.0},
        "anthropic": {
            "model": "claude-opus-4-8",
            "ok": False,
            "transient": False,
            "error_type": "bad_request",
            "at": 1000.0,
        },
        "gemini": {
            "model": "gemini-pro-latest",
            "ok": False,
            "transient": True,
            "error_type": "rate_limited",
            "at": 1000.0,
        },
    }
    kept, excluded = llm_factory.rows_after_preflight(rows, status, now=1500.0)
    assert [n for n, _ in kept] == ["openai", "gemini"], "transient failures never exclude a row"
    assert [e["name"] for e in excluded] == ["anthropic"]
    # Expiration is diagnostic; elapsed time is not evidence of recovery.
    kept_later, excluded_later = llm_factory.rows_after_preflight(
        rows, status, now=1000.0 + llm_factory._ROW_PREFLIGHT_TTL_S + 1
    )
    assert [name for name, _ in kept_later] == ["openai", "gemini"]
    assert excluded_later[0]["name"] == "anthropic"
    assert excluded_later[0]["observation_expired"] is True


def test_a_row_never_preflighted_is_admitted():
    kept, excluded = llm_factory.rows_after_preflight([("openai", "gpt-5.5")], {}, now=1.0)
    assert kept == [("openai", "gpt-5.5")] and excluded == []


# ── D8: an unresolved Key Vault reference must refuse boot, by name only ──
def test_unresolved_keyvault_reference_is_detected_by_name_without_echoing_the_value():
    values = {
        "SECRET_KEY": "@Microsoft.KeyVault(SecretUri=https://kv.vault.azure.net/secrets/SECRET-KEY/abc)",
        "OPENAI_API_KEY": "sk-real",
        "CRON_SECRET": "  @Microsoft.KeyVault(SecretUri=x)",
        "NOT_A_SECRET": "@Microsoft.KeyVault(SecretUri=y)",
    }
    assert cc.unresolved_keyvault_references(values) == ["SECRET_KEY", "CRON_SECRET"]


def test_settings_refuse_to_boot_with_an_unresolved_reference(monkeypatch):
    from app.core.config import Settings

    base = {n: v for n, v in Settings().model_dump().items()}
    base["CRON_SECRET"] = (
        "@Microsoft.KeyVault(SecretUri=https://kv.vault.azure.net/secrets/CRON-SECRET/1)"
    )
    with pytest.raises(ValueError) as exc:
        Settings(**base)
    msg = str(exc.value)
    assert "CRON_SECRET" in msg and "SecretUri" not in msg


# ── fingerprint: deterministic, changes with a non-secret, blind to secret values ──
def test_fingerprint_is_stable_and_never_depends_on_a_secret_value():
    a = {"ENVIRONMENT": "production", "OPENAI_API_KEY": "sk-one", "PLAN_V2_MAX_INFLIGHT": 6}
    b = {"ENVIRONMENT": "production", "OPENAI_API_KEY": "sk-two", "PLAN_V2_MAX_INFLIGHT": 6}
    c = {"ENVIRONMENT": "production", "OPENAI_API_KEY": "sk-one", "PLAN_V2_MAX_INFLIGHT": 7}
    d = {"ENVIRONMENT": "production", "OPENAI_API_KEY": "", "PLAN_V2_MAX_INFLIGHT": 6}
    assert cc.config_fingerprint(a) == cc.config_fingerprint(b), (
        "a rotated secret keeps the fingerprint"
    )
    assert cc.config_fingerprint(a) != cc.config_fingerprint(c), "a changed setting changes it"
    assert cc.config_fingerprint(a) != cc.config_fingerprint(d), "a missing secret changes it"
    assert re.fullmatch(r"[0-9a-f]{64}", cc.config_fingerprint(a))


# ── D9: the slot is part of the telemetry role name ──
def test_service_name_carries_declared_deployment_class(monkeypatch):
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert cc.service_name_for_slot("myrehab-api") == "myrehab-api-staging"
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")
    assert cc.service_name_for_slot("myrehab-api") == "myrehab-api"


def test_undeclared_class_never_borrows_environment_identity(monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert cc.slot_name() == "undeclared"
    assert cc.service_name_for_slot() == "myrehab-api-undeclared"


def test_boot_preflight_gate_covers_staging():
    # S1 (host f05febb3): the preflight is skipped only outside a real deployment, decided by the
    # DEPLOYMENT_CLASS (staging and production run it); no ENVIRONMENT label is read for it.
    src = (REPO / "app" / "main.py").read_text(encoding="utf-8")
    preflight = src.split("run_llm_preflight")[1][:2000]
    assert "elif _under_pytest or not _real_deployment():" in src
    assert "settings.ENVIRONMENT" not in preflight and "not settings.is_production" not in preflight


# ── D10: exporter loggers are muted at import of the app ──
def test_exporter_loggers_are_muted_once_the_app_module_is_imported():
    for n in cc.EXPORTER_LOGGERS:
        logging.getLogger(n).setLevel(logging.DEBUG)
    assert not cc.exporter_loggers_muted()
    cc.mute_exporter_loggers()
    assert cc.exporter_loggers_muted()
    src = (REPO / "app" / "main.py").read_text(encoding="utf-8")
    assert "_mute_exporter_loggers()" in src, "main.py applies the mute at import"


# ── pricing: every routing model must have an explicit row; gaps are reported ──
def test_pricing_coverage_reports_gaps_instead_of_defaulting_silently():
    cov = pricing_coverage([*routing_models().values(), "model-that-does-not-exist", ""])
    assert all(cov[m] for m in routing_models().values()), "routing models are priced explicitly"
    assert cov["model-that-does-not-exist"] is False
    assert "" not in cov


# ── D4: the non-plan OpenAI leg never sends the legacy parameter ──
def test_llm_router_openai_leg_uses_max_completion_tokens():
    src = (REPO / "app" / "services" / "llm_router.py").read_text(encoding="utf-8")
    calls = re.findall(r"chat\.completions\.create\((.*?)\)\s*,?\s*\n\s*timeout=", src, flags=re.S)
    assert calls, "expected the OpenAI chat.completions.create sites"
    for c in calls:
        assert "max_completion_tokens=" in c
        assert re.search(r"\bmax_tokens=", c) is None


# ── attestation shape: what the deploy gate asserts on ──
def test_attestation_block_has_the_fields_the_deploy_gate_reads(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    block = cc.attestation(get_settings(), alembic_head="v1099_plan_generation_calls")
    for key in (
        "fingerprint",
        "environment",
        "slot",
        "alembic_head",
        "unresolved_keyvault_references",
        "secrets",
        "exporter_loggers_muted",
        "telemetry_service_name",
        "providers",
    ):
        assert key in block, key
    assert block["slot"] == "staging"
    assert block["alembic_head"] == "v1099_plan_generation_calls"
    assert block["unresolved_keyvault_references"] == []
    assert all(set(s) == {"name", "present"} for s in block["secrets"]), (
        "presence only, never a value"
    )
    providers = block["providers"]
    if "error" not in providers:
        assert set(providers) >= {
            "rows",
            "active_primary_model",
            "routing_models",
            "pricing_covers",
        }
