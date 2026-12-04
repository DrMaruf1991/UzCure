"""HX A F5 / H3 §5 / FA H2 residual: `force_tool` is sent and never read.

`LLMRequest.force_tool` existed so the Anthropic adapter could force a tool call
and switch thinking off; the byte-identical cutover re-sends it enabled lived in
the deleted use_case. The only adapter left (OpenAI Responses, strict
json_schema) never reads it, yet five call sites still set it, so a reader of
the request believes a control exists. Removing it needs the call sites, which
are in files owned by the pipeline/recovery agents:

    application/candidate_recovery.py:92
    application/ports.py:255 (the field)

All removed on fix/ledger-prompts-verifier (the OM-4 wave owns
candidate_recovery); the former strict xfail is a passing test.

The pipeline call sites (candidate_pipeline.py assess/author, verification.py
verify/repair) were removed on fix/ledger-prompts-verifier and are pinned below.

The field is gone; these tests keep it gone.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from app.features.plan_generation.application.ports import LLMRequest


def test_the_only_adapter_never_reads_force_tool():
    from app.features.plan_generation.infrastructure import openai_provider

    assert "force_tool" not in inspect.getsource(openai_provider)


def test_the_request_contract_has_no_force_tool():
    assert "force_tool" not in {f.name for f in dataclasses.fields(LLMRequest)}


def test_no_pipeline_call_site_sets_force_tool():
    from app.features.plan_generation.application import candidate_pipeline
    from app.features.plan_generation.application.pipeline import verification

    for module in (candidate_pipeline, verification):
        assert "force_tool=" not in inspect.getsource(module), module.__name__
