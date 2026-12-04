"""The test suite must not be able to make a paid provider call.

The canonical spec is explicit that paid LLM generation is not a debugger, and
`conftest.py` fail-closes hard on the database while reading every provider key
with `setdefault` -- so a REAL key in the developer's shell survived into the
run untouched. That is backwards. A test that reaches Postgres by accident costs
nothing; one that reaches a frontier model by accident bills a clinical-scale
prompt AND makes a green run depend on an external service.

A key that is absent stays absent, because the "no provider configured" paths
are real behaviour under test. Only a genuine-looking key is neutralised.
"""

from __future__ import annotations

import os

import pytest

_PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")

# Prefixes real vendor keys actually use. A value carrying one of these inside a
# test process means a real credential reached the suite.
_REAL_SHAPES = ("sk-ant-api", "sk-proj-", "sk-or-", "AIzaSy")


@pytest.mark.parametrize("key", _PROVIDER_KEYS)
def test_no_real_provider_credential_is_live_in_the_suite(key):
    value = os.environ.get(key)
    if not value:
        return  # absent is fine, and is itself behaviour under test
    lowered = value.lower()
    assert any(m in lowered for m in ("test", "placeholder", "fake", "dummy")), (
        f"{key} does not look like a placeholder. A test run holding a real "
        "credential can bill a clinical-scale generation."
    )
    assert not any(value.startswith(p) for p in _REAL_SHAPES), (
        f"{key} carries a real vendor key prefix"
    )


def test_the_neutraliser_leaves_an_absent_key_absent():
    """Fabricating a key would make 'no provider configured' untestable."""
    import io
    import pathlib

    src = pathlib.Path("tests/conftest.py").read_text(encoding="utf-8")
    assert "if _value and not any(" in src, (
        "the guard must act only on a key that is actually set"
    )


def test_the_neutraliser_covers_every_provider_the_config_reads():
    """A new provider must not silently escape the guard."""
    import pathlib
    import re

    config = pathlib.Path("app/core/config.py").read_text(encoding="utf-8")
    referenced = set(re.findall(r"\b(?:OPENAI|ANTHROPIC|GEMINI|GOOGLE)_API_KEY\b", config))
    conftest = pathlib.Path("tests/conftest.py").read_text(encoding="utf-8")
    missing = {k for k in referenced if k not in conftest}
    assert not missing, f"provider key(s) not neutralised by conftest: {sorted(missing)}"
