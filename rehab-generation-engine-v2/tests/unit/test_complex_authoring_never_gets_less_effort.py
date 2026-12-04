"""LM-4: a complex case never authors with less deliberation than a moderate one.

The complexity levers for authoring were: moderate -> effort one step up; complex -> model tier one step up
at base effort. Staging pins the author model (OPENAI_REHAB_AUTHOR_MODEL), and the provider then ignores the
tier for authoring (openai_provider.py), so a complex case authored at "medium" while a moderate case got
"high" (W7, measured: 806 vs 3,379 median reasoning tokens). When the author model is fixed, the complex
lever is the effort step instead of a tier step nobody honours.
"""
from types import SimpleNamespace

from app.features.plan_generation.application.candidate_budget import EFFORTS, budget_for

AUTHOR = "author_grounded_rehabilitation_plan"
MODERATE = SimpleNamespace(complexity_class="moderate", complexity_drivers=("a",))
COMPLEX = SimpleNamespace(complexity_class="complex", complexity_drivers=("a", "b", "c"))


def test_with_a_fixed_author_model_complex_authoring_gets_at_least_moderate_effort():
    moderate = budget_for(AUTHOR, MODERATE, author_model_fixed=True)
    complex_ = budget_for(AUTHOR, COMPLEX, author_model_fixed=True)
    assert EFFORTS.index(complex_.thinking_effort) >= EFFORTS.index(moderate.thinking_effort)
    assert complex_.routing_tier == moderate.routing_tier  # no tier step that the provider would ignore


def test_with_a_free_model_complex_authoring_keeps_its_stronger_tier():
    base = budget_for(AUTHOR, MODERATE)
    complex_ = budget_for(AUTHOR, COMPLEX)
    assert complex_.routing_tier != base.routing_tier


def test_the_pipeline_factory_knows_when_the_author_model_is_fixed(monkeypatch):
    from app.core.config import settings
    from app.features.plan_generation.application.candidate_pipeline import build_candidate_pipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD

    policy = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    monkeypatch.setattr(settings, "OPENAI_REHAB_AUTHOR_MODEL", "gpt-6-sol", raising=False)
    pinned = build_candidate_pipeline(llm=object(), evidence_retriever=object(), exercise_repo=object(),
                                      policy=policy, provider_name="openai")
    assert pinned._author_model_fixed is True
    monkeypatch.setattr(settings, "OPENAI_REHAB_AUTHOR_MODEL", "", raising=False)
    free = build_candidate_pipeline(llm=object(), evidence_retriever=object(), exercise_repo=object(),
                                    policy=policy, provider_name="openai")
    assert free._author_model_fixed is False
