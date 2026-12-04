"""Public candidate outcome uses actual author identity and physical usage."""
from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _run


def test_candidate_reports_author_model_and_all_physical_attempt_usage(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome = _run(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    for call in outcome.calls:
        call.model, call.provider, call.estimated_cost_usd = "verifier-model", "verifier-provider", .01
        if call.operation == "author_grounded_rehabilitation_plan":
            call.model, call.provider = "author-model", "author-provider"
            call.replayed = True  # identity remains known even when this layer was resumed
    outcome.physical_call_accounting = {
        "physical_calls": 4, "per_stage": {"assess_patient_context": 3, "verify_complete_artifact": 1},
        "input_tokens": 333, "output_tokens": 444, "cache_read_tokens": 55, "latency_ms": 6789,
        "estimated_cost_usd": .1234, "unknown_usage_calls": 1, "cost_is_partial": True,
    }
    public = to_generation_outcome(outcome, "en")
    assert public.llm_model == "author-model" and public.llm_provider == "author-provider"
    assert public.estimated_cost_usd == .1234
    assert (public.llm_input_tokens, public.llm_output_tokens, public.llm_cache_read_tokens, public.llm_latency_ms) == (333, 444, 55, 6789)
    assert public.safety_meta["physical_call_accounting"]["cost_is_partial"] is True


def test_resumed_candidate_identifies_attempt_usage_without_recounting_replayed_calls():
    outcome = _run(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    for call in outcome.calls:
        call.replayed = call.operation != "verify_complete_artifact"
    public = to_generation_outcome(outcome, "en")
    assert public.safety_meta["replayed_calls"] == 2
    assert public.safety_meta["physical_calls"] == sum(not call.replayed for call in outcome.calls)
    assert public.safety_meta["physical_call_accounting_scope"] == "execution_attempt"
    assert public.safety_meta["whole_job_usage_source"] == "job.stage_usage"
