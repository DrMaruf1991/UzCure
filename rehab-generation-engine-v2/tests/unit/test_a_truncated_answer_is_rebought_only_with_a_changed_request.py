"""A truncated answer is never re-bought (owner, 2026-10-09: exactly three paid calls).

Was: re-bought only with a changed request (OM-4, HX R1-03, R2-01, B§1/C3,
C-C7(c)): one technical retry after LLM_TRUNCATED with the ceiling raised to the
model's stated limit. Measured: 14 staging truncations, $2.88, 16-41k ceilings
exhausted. Under the three-call contract the truncated request is the stage's
one call whatever its ceiling: the job ends typed (OUTPUT_TRUNCATED, four
languages), no later layer is bought and no authored content is delivered.

Driven through the real CandidatePipeline and CandidateRecoveryProvider (bench
doubles, no network).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.review_localization import finding_detail
from app.features.plan_generation.domain.errors import ToolCallMissingError
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run
from tests.never_fail_support import no_authored_content

MODEL_LIMIT = 128_000


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _truncating(times: int, *, used: int | None = None):
    seen: list[int] = []

    def author(req, value):
        seen.append(req.max_output_tokens)
        if len(seen) <= times:
            err = ToolCallMissingError("truncated", code="LLM_TRUNCATED")
            err.output_ceiling = used if used is not None else req.max_output_tokens * 2
            err.model_output_limit = MODEL_LIMIT
            raise err
        return candidate_hooks.author(req, value)

    return author, seen


def _author_calls(provider):
    return [c.stage for c in provider.calls].count("author_grounded_rehabilitation_plan")


def test_one_truncation_ends_typed_with_no_further_call():
    author, seen = _truncating(1)
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert len(seen) == 1, "the truncated request was the author's one call"
    assert _author_calls(provider) == 1
    assert no_authored_content(outcome.artifact)
    assert outcome.failure == "output_truncated"
    assert "verify_complete_artifact" not in [c.stage for c in provider.calls]
    finding = next(f for f in outcome.findings if f.get("kind") == "output_truncated")
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, language)


def test_a_truncation_at_the_models_limit_is_not_rebought():
    author, seen = _truncating(1, used=MODEL_LIMIT)
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert len(seen) == 1, "an identical request would reproduce the truncation"
    assert outcome.failure == "output_truncated"
