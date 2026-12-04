"""Cached input tokens are measured, not assumed to be zero.

The OpenAI provider hardcoded ``cache_read_tokens=0`` with the comment that
"Anthropic-style cache token fields don't apply to OpenAI". They do: OpenAI
returns ``usage.prompt_tokens_details.cached_tokens`` and charges cached input
at a reduced rate.

The effect was not cosmetic. Every plan is generated in five segmented calls
that share a large system prefix, and across 32 real jobs in production
``__meta.cache_read_tokens`` read 0 every time against ~51,000 input tokens per
job. That is the one number that would say whether the shared prefix is being
cached, and it was a constant, so the system was reporting a cost it could not
measure.

Note on billing: ``prompt_tokens`` from OpenAI INCLUDES the cached tokens,
which is the opposite of Anthropic, where ``input_tokens`` excludes them. Any
future discount must be applied by splitting prompt_tokens, never by adding.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.openai_provider import (
    cached_prompt_tokens,
)


def _usage(prompt: int, cached: int | None) -> SimpleNamespace:
    details = None if cached is None else SimpleNamespace(cached_tokens=cached)
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=100,
        prompt_tokens_details=details,
    )


def test_reports_what_openai_says_was_cached() -> None:
    assert cached_prompt_tokens(_usage(51_000, 45_056)) == 45_056


def test_zero_when_nothing_was_cached() -> None:
    assert cached_prompt_tokens(_usage(900, 0)) == 0


def test_zero_when_the_field_is_absent() -> None:
    """Older API versions and stubs omit the block entirely."""
    assert cached_prompt_tokens(_usage(900, None)) == 0


def test_zero_when_there_is_no_usage_at_all() -> None:
    assert cached_prompt_tokens(None) == 0


@pytest.mark.parametrize("bad", ["45056", -3, object()])
def test_a_value_that_is_not_a_count_reads_as_zero(bad: object) -> None:
    """A wrong type must not propagate into a cost figure or crash a job."""
    assert cached_prompt_tokens(_usage(900, bad)) == 0  # type: ignore[arg-type]


def test_never_exceeds_the_prompt_it_came_from() -> None:
    """Cached tokens are a subset of prompt_tokens; a larger value is nonsense."""
    assert cached_prompt_tokens(_usage(1_000, 5_000)) == 1_000
