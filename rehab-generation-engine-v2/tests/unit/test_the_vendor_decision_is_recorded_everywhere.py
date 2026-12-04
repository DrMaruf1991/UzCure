"""A vendor other than the configured one never serves silently.

Staging 2026-10-16: PLAN_LLM_PROVIDER=anthropic, a valid key, and four jobs
(00a30058, 695a472f, 91da94ab, 96c9d419) ran every request on OpenAI because
the Claude adapter cannot serve the ASSESS and AUTHOR contracts (grammar too
large, vendor 400). The decision was one process log line; the job row, the
call ledger (`fallback_reason` empty) and the job read said nothing.

The decision is now a record (infrastructure/provider_selection.py): built by
the factory, pinned on the leaf, written on the job, stamped on the ledger,
served by the job read and graded by the self-check.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.features.plan_generation.application.job_truth import self_check
from app.features.plan_generation.infrastructure import anthropic_provider as ap
from app.features.plan_generation.infrastructure import llm_factory as factory
from app.features.plan_generation.infrastructure import provider_availability
from app.features.plan_generation.infrastructure.provider_selection import (
    EVENT_TYPE,
    PRIMARY_AVAILABLE,
    PRIMARY_MODELS_UNAVAILABLE,
    PRIMARY_SCHEMA_INELIGIBLE,
    ProviderSelection,
    check_selection,
    latest_selection,
    record_selection,
    selection_of,
    substitution_reason,
)

OPENAI_FIXTURE = "sk-openai-test-placeholder"
ANTHROPIC_FIXTURE = "sk-ant-test-placeholder"


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setattr(factory, "_row_preflight", {})
    settings = get_settings()
    monkeypatch.setattr(settings, "PLAN_LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(settings, "PLAN_LLM_FALLBACK_PROVIDER", "openai")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", OPENAI_FIXTURE)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", ANTHROPIC_FIXTURE)
    yield


def _models(monkeypatch, *, anthropic: bool = True, openai: bool = True):
    def available(provider, **_kwargs):
        return {"anthropic": anthropic, "openai": openai}[provider._configured_provider_name]

    monkeypatch.setattr(provider_availability, "models_available", available)


def test_the_real_contracts_are_served_by_the_configured_vendor_schema_guided(monkeypatch):
    """The real contracts (assess 108 / author 129 grammar properties) no longer make Claude
    ineligible (R1a): the configured vendor serves, and the record names the stages it serves
    without the grammar. Staging 2026-10-16 ran the same contracts on OpenAI, unrecorded."""
    _models(monkeypatch)
    provider = factory._bootstrap_from_env()
    selection = selection_of(provider)
    assert selection.configured == selection.effective == "anthropic"
    assert selection.substituted is False and selection.reason == PRIMARY_AVAILABLE
    assert set(selection.stage_problems) == {"assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact", "verify_complete_artifact:numeric"},         "verify (union discriminator unenforced) and its numeric shape (53 grammar properties) are served schema-guided too"
    assert all(any(p.startswith(("grammar_properties=", "union branch discriminator unenforced")) for p in problems) for problems in selection.stage_problems.values())
    assert substitution_reason(selection) is None
    assert provider._selection_reason == "primary_available"


def test_a_recorded_schema_substitution_from_before_the_schema_guided_mode_still_grades():
    served = {"configured": "anthropic", "effective": "openai", "reason": PRIMARY_SCHEMA_INELIGIBLE, "substituted": True}
    assert check_selection(served) == []
    assert substitution_reason(ProviderSelection("anthropic", "openai", PRIMARY_SCHEMA_INELIGIBLE)) == \
        "vendor:anthropic>openai:primary_schema_ineligible"


def test_a_primary_whose_contracts_fit_the_grammar_records_no_guided_stage(monkeypatch):
    monkeypatch.setattr(ap, "stage_contract_problems", lambda: {})
    _models(monkeypatch)
    selection = selection_of(factory._bootstrap_from_env())
    assert selection.configured == selection.effective == "anthropic"
    assert selection.substituted is False and selection.reason == PRIMARY_AVAILABLE
    assert selection.stage_problems == {} and substitution_reason(selection) is None


def test_a_primary_whose_models_do_not_answer_is_a_recorded_model_substitution(monkeypatch):
    monkeypatch.setattr(ap, "stage_contract_problems", lambda: {})
    _models(monkeypatch, anthropic=False)
    selection = selection_of(factory._bootstrap_from_env())
    assert (selection.configured, selection.effective, selection.reason) == ("anthropic", "openai", PRIMARY_MODELS_UNAVAILABLE)
    assert substitution_reason(selection) == "vendor:anthropic>openai:primary_models_unavailable"


def test_health_carries_the_same_record(monkeypatch):
    _models(monkeypatch, anthropic=False)
    contract = factory.active_provider_contract()
    assert contract["provider"] == "openai"
    assert contract["provider_selection"]["configured"] == "anthropic"
    assert contract["provider_selection"]["effective"] == "openai"
    assert contract["provider_selection"]["reason"] == PRIMARY_MODELS_UNAVAILABLE
    assert contract["provider_selection"]["substituted"] is True


def test_the_record_is_read_through_any_wrapper_and_defaults_for_an_unpinned_leaf():
    leaf = SimpleNamespace(_configured_provider_name="fixture")
    wrapped = SimpleNamespace(_inner=SimpleNamespace(_inner=leaf))
    selection = selection_of(wrapped)
    assert selection == ProviderSelection("fixture", "fixture", PRIMARY_AVAILABLE, {}, selection.decided_at)


def test_the_self_check_holds_a_substitution_without_a_stated_reason():
    served = {"configured": "anthropic", "effective": "openai", "reason": PRIMARY_SCHEMA_INELIGIBLE, "substituted": True}
    assert check_selection(served) == []
    silent = {"configured": "anthropic", "effective": "openai", "reason": PRIMARY_AVAILABLE, "substituted": True}
    assert [v["invariant"] for v in check_selection(silent)] == ["vendor_substituted_without_reason"]
    contradictory = {"configured": "anthropic", "effective": "anthropic", "reason": PRIMARY_SCHEMA_INELIGIBLE}
    assert [v["invariant"] for v in check_selection(contradictory)] == ["vendor_reason_without_substitution"]
    assert check_selection(None) == []
    body = {"provider_selection": silent, "stage_timeline": [], "clinical_stages": []}
    assert self_check(body)["consistent"] is False
    assert "vendor_substituted_without_reason" in {v["invariant"] for v in self_check(body)["violations"]}


@pytest.fixture
def event_ledger():
    """An in-memory event ledger (the shape tests/features/plan_generation/jobs/conftest.py uses)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from tests.fixture_schema import create_tables
    from app.models.plan_generation_event import PlanGenerationEvent

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, [PlanGenerationEvent.__table__])
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def test_the_decision_survives_as_a_job_event(event_ledger):
    from app.features.plan_generation.infrastructure.clinical_stages import _projection_events

    selection = ProviderSelection("anthropic", "openai", PRIMARY_SCHEMA_INELIGIBLE,
                                  {"assess_patient_context": ["grammar_properties=108>=80"]})
    with event_ledger() as db:
        record_selection(db, job_id="job-vendor", attempt=1, selection=selection)
        db.commit()
        events = _projection_events(db, "job-vendor")
    assert [e.event_type for e in events] == [EVENT_TYPE]
    served = latest_selection(events)
    assert served["configured"] == "anthropic" and served["effective"] == "openai"
    assert served["reason"] == PRIMARY_SCHEMA_INELIGIBLE and served["substituted"] is True
    assert served["stage_problems"] == {"assess_patient_context": ["grammar_properties=108>=80"]}
    assert check_selection(served) == []
