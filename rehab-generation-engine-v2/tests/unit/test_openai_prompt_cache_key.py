"""Requests that share a prefix must route to the same cache.

`test_prompt_prefix_is_cacheable` proves the prefix repeats byte-for-byte
between generations, and production still measured `cache_read_tokens` 0 on 32
consecutive jobs. A repeating prefix is necessary but not sufficient: OpenAI's
cache is per-machine, and without a routing hint identical prefixes scatter
across machines and each one misses.

`prompt_cache_key` is that hint. Deriving it from the prefix itself is correct
by construction — same prefix, same key; different prefix, different key — and
gives it exactly the cardinality the workload has: one key per
segment x language x specialty, not one per request.

Nothing the model reads changes. This is routing only.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.openai_provider import (
    prompt_cache_key_for,
)

TOOLS = '[{"function": {"name": "submit_plan", "parameters": {"a": 1}}}]'
SYSTEM = "You are a rehabilitation planner. " * 40


def test_the_same_prefix_gives_the_same_key() -> None:
    assert prompt_cache_key_for(TOOLS, SYSTEM) == prompt_cache_key_for(TOOLS, SYSTEM)


def test_a_different_tool_schema_gives_a_different_key() -> None:
    other = TOOLS.replace('"a": 1', '"b": 2')
    assert prompt_cache_key_for(TOOLS, SYSTEM) != prompt_cache_key_for(other, SYSTEM)


def test_a_different_system_block_gives_a_different_key() -> None:
    assert prompt_cache_key_for(TOOLS, SYSTEM) != prompt_cache_key_for(TOOLS, SYSTEM + "!")


def test_the_boundary_between_tools_and_system_cannot_be_slid() -> None:
    """"ab" + "c" and "a" + "bc" are different prefixes and must not collide."""
    assert prompt_cache_key_for("ab", "c") != prompt_cache_key_for("a", "bc")


def test_the_key_is_short_and_safe_to_send() -> None:
    key = prompt_cache_key_for(TOOLS, SYSTEM)
    assert key.isascii() and key.isalnum()
    assert 8 <= len(key) <= 64


def test_the_key_carries_no_prompt_content() -> None:
    """It is sent to a third party and logged, so it must be a digest only."""
    system = "Patient Aziza Karimova, born 1961-04-02, oncology follow-up."
    key = prompt_cache_key_for(TOOLS, system)
    for fragment in ("Aziza", "Karimova", "1961", "oncology"):
        assert fragment.lower() not in key.lower()


def test_empty_inputs_still_produce_a_key() -> None:
    """A provider with no system blocks must not crash on the way out."""
    assert prompt_cache_key_for("", "")
