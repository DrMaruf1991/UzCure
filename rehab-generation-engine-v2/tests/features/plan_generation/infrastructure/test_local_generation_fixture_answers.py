"""What the local fixture provider must answer for a generation to reach a plan.

Three defects stood between a local run and a plan after evidence was fixed, and
each one surfaced as a CLINICAL failure rather than a fixture one — which is why
they are pinned here rather than left to the next person to rediscover from a
job row.

    job 95e7da7d  SCHEMA_VALIDATION_FAILED                a recording of the
                  "plan_metadata: Field required | ..."   wrong pipeline shape
    job d1eee87a  preassembly_claim_graph_rejected        every claim rejected
                  expected=38 judged=38 refused=38        for no stated reason
    jobs 8f092d82 wrong output script / LANGUAGE_MISMATCH  every language
    44d1764f      / empty offending-path list             synthesised in Latin
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.infrastructure.fixture_provider import _SCRIPT_BY_LANGUAGE, FixtureLLMProvider, _missing_required, script_for_language
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    observed_script,
    script_mismatch_paths,
)


def _request(**kwargs) -> SimpleNamespace:
    """An LLMRequest-shaped double. SimpleNamespace on purpose: `target_language`
    is ABSENT on the real dataclass, and a test that supplies it would not be
    testing the path that broke."""
    return SimpleNamespace(**{"system": [], "user_message": "", "tool_schema": {}, **kwargs})


@pytest.mark.parametrize("constraint", [
    {"enum": [CONTRACT_VERSION]},
    {"const": CONTRACT_VERSION},
    {"$ref": "#/$defs/ContractVersion"},
])
def test_fixture_preserves_tool_contract_when_prompt_also_names_policy_version(constraint):
    """Replay job 02dd0c7a: policy prose must not overwrite the tool schema."""
    from app.features.plan_generation.policy.failure_policy import schema_violations

    schema = {
        "type": "object", "required": ["contract_version"],
        "properties": {"contract_version": {"type": "string", **constraint}},
        "$defs": {"ContractVersion": {"type": "string", "enum": [CONTRACT_VERSION]}},
    }
    request = _request(
        system=[{"type": "text", "text": f"Policy rehab-policy-bundle/1.0.0; output {CONTRACT_VERSION}."}],
        tool_schema=schema, generation_stage="assess_patient_context",
    )
    response = asyncio.run(FixtureLLMProvider().call_with_tool(request))
    assert schema_violations(response.tool_input, schema) == []
    assert response.tool_input["contract_version"] == CONTRACT_VERSION


# ── A recording answers the pipeline it was recorded from ──────────────────


def test_the_shipped_local_fixture_is_checked_by_this_rule():
    """`_missing_required` walks nested `required`, not just the top level."""
    schema = {
        "type": "object",
        "required": ["a", "b"],
        "properties": {
            "b": {
                "type": "array",
                "items": {"type": "object", "required": ["c"], "properties": {"c": {}}},
            }
        },
    }

    assert _missing_required({"a": 1, "b": [{}]}, schema, schema) == ["b[0].c"]
    assert _missing_required({"a": 1, "b": [{"c": 2}]}, schema, schema) == []


# ── Answer about every claim the request listed ─────────────────────────────

_VERIFY_SCHEMA = {
    "type": "object",
    "required": ["verdicts", "patient_context_verdicts", "derived_structure_verdicts"],
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_path": {"type": "string"},
                    "supported": {"type": "boolean"},
                    "grounding_source": {"type": "string"},
                    "evidence_pmids": {"type": "array", "items": {"type": "string"}},
                    "applicability": {"type": "string"},
                    "conflict_status": {"type": "string"},
                    "freshness_status": {"type": "string"},
                },
            },
        },
        "patient_context_verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_path": {"type": "string"},
                    "supported": {"type": "boolean"},
                    "fully_entailed": {"type": "boolean"},
                    "required_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "derived_structure_verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_path": {"type": "string"},
                    "consistent": {"type": "boolean"},
                    "conflicts_with_case": {"type": "boolean"},
                },
            },
        },
    },
}

_CLAIMS = {
    "claims": [
        {
            "claim_path": "safety_alerts.0.alert",
            "claim_text": "x",
            "author_declared_support": {
                "grounding_source": "external_evidence",
                "evidence_pmids": ["12345678"],
            },
        },
        {
            "claim_path": "reassessment.0",
            "claim_text": "y",
            "author_declared_support": {
                "grounding_source": "patient_context",
                "required_fact_ids": ["fact-1"],
            },
        },
        {
            "claim_path": "phases.2.duration",
            "claim_text": "z",
            "author_declared_support": {"grounding_source": "derived_plan_structure"},
        },
    ]
}


# ── The language the request asked for ──────────────────────────────────────


def test_the_real_request_carries_no_target_language():
    """The fallback below is not hypothetical, it is the only path that runs.

    `LLMRequest` has no such field; only `candidate_pipeline` passes one, and it
    is default-off. So `getattr(req, "target_language", None)` was None on every
    call the incumbent pipeline makes."""
    from app.features.plan_generation.application.ports import LLMRequest

    request = LLMRequest(system=[], user_message="", tool_schema={}, tool_name="t")

    assert getattr(request, "target_language", None) is None
    assert script_for_language(getattr(request, "target_language", None)) == "alpha"


def test_a_synthesised_plan_passes_its_own_language_gate():
    """A synthesised plan is in the script its language demands, field by field
    and by share.

    A Cyrillic plan is judged on the SHARE of its letters, counted over the
    serialised plan with its English field names included, and a one-word
    placeholder could not reach the 0.20 floor on a real plan (0.153 measured on
    job 7a23ae4c). The Uzbek-Latin word-list gate that once also demanded an
    Uzbek "signal" is deleted (SPEC-X4): script is what the server checks."""
    # Field names in English, values synthesised — the shape the gate actually
    # sees, since it is handed `plan.model_dump_json()`.
    def plan(word: str) -> dict:
        return {
            "phases": [
                {"phase_name": word, "duration": word, "goal": word, "exercises": [word] * 4}
                for _ in range(3)
            ],
            "safety_alerts": [{"alert": word, "detail": word}],
            "reassessment": [word],
            "uncertainty": [word],
        }

    for code, language in (
        ("en", PlanLanguage.EN),
        ("uz", PlanLanguage.UZ),
        ("ru", PlanLanguage.RU),
        ("uz-cyrl", PlanLanguage.UZ_CYRILLIC),
    ):
        synthesised = plan(script_for_language(code))
        serialised = json.dumps(synthesised, ensure_ascii=False)
        assert observed_script(serialised) == expected_script(language), code
        assert script_mismatch_paths(synthesised, language) == [], code

    for code in ("ru", "uz-cyrl"):
        assert len(_SCRIPT_BY_LANGUAGE[code].split()) > 1, code


def test_every_delivered_language_has_a_placeholder():
    assert set(_SCRIPT_BY_LANGUAGE) == {"en", "uz", "ru", "uz-cyrl"}


# -- What the provider itself does with a recording, at call time -----------

_INTERPRETATION_SCHEMA = {
    "type": "object",
    "required": ["risks", "contraindications"],
    "properties": {
        "risks": {"type": "array", "items": {"type": "string"}},
        "contraindications": {"type": "array", "items": {"type": "string"}},
    },
}


def _fixture_dir(calls: list[dict]) -> str:
    directory = Path(tempfile.mkdtemp())
    (directory / "recording.json").write_text(
        json.dumps({"source": "test", "calls": calls}), encoding="utf-8"
    )
    return str(directory)


def _answer(provider: FixtureLLMProvider, **request_kwargs):
    request = _request(generation_stage="clinical_interpretation", **request_kwargs)
    return asyncio.new_event_loop().run_until_complete(provider.call_with_tool(request))


def test_a_recording_that_answers_this_schema_is_used():
    """The other direction, or the drop above would be indistinguishable from
    never replaying anything at all."""
    provider = FixtureLLMProvider(
        fixture_dir=_fixture_dir(
            [
                {
                    "stage": "clinical_interpretation",
                    "prompt_sha": "*",
                    "response_json": {
                        "risks": ["falls"],
                        "contraindications": ["uncontrolled hypertension"],
                    },
                }
            ]
        )
    )

    response = _answer(provider, tool_schema=_INTERPRETATION_SCHEMA)

    assert provider.calls[-1]["source"] == "recorded"
    assert response.tool_input["risks"] == ["falls"]
    assert provider._recorded is not None
