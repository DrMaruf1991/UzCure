"""PERMANENT GUARD (staging 2026-10-17, API 8a6b5e84, jobs 270c0634 and f9416806): every verify call
to Claude answered 400 "Schema is too complex." (req_011Cg7k37uuFAruQyviZL6gp, req_011Cg7k5E34N69p7QHdACAzk).
Replayed: the dispatched wire as sent -> 400; the same wire without its one `pattern` -> 200; a
trivial `^\\S` on a top-level string -> 400 (req_011Cg7m7oQvNDGPMTqDXaG9h). The adapter had sent every
regex as "enforced" and its preflight compiled the bare verify contract, not the coverage wire every
job dispatches, so boot passed while every verify failed. Fixtures: the recorded tool schema and the
wire as sent (ledger row 1850)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from app.features.plan_generation.infrastructure import anthropic_provider as ap

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude"
TOOL_SCHEMA = json.loads((FIXTURES / "verify_tool_schema_staging_row1850_2026-10-17.json").read_text(encoding="utf-8"))
WIRE_AS_SENT = json.loads((FIXTURES / "verify_wire_as_sent_staging_row1850_2026-10-17.json").read_text(encoding="utf-8"))
# The largest shape a job dispatches, built by with_presentation_fidelity(..., include_numeric=True)
# with no regex: 53 grammar properties, refused live 2026-10-17 "The compiled grammar is too large"
# (req_011Cg7pUr9p3qztMRLPvy4QE); the plain four-presentation shape (43) is accepted.
WIRE_NUMERIC = json.loads((FIXTURES / "verify_wire_numeric_four_presentations_2026-10-17.json").read_text(encoding="utf-8"))


def _nodes(node, path=""):
    if isinstance(node, dict):
        yield path or "/", node
        for key, value in node.items():
            yield from _nodes(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _nodes(value, f"{path}/{i}")


def test_the_recorded_verify_contract_carries_one_regex():
    patterns = [(path, node["pattern"]) for path, node in _nodes(TOOL_SCHEMA) if "pattern" in node]
    assert patterns == [("/properties/verdicts/items/anyOf/1/properties/claim_path", r"^statements\.disclosure_")], patterns


def test_the_wire_as_sent_is_now_refused_locally_before_any_request():
    """What the vendor refused live, the preflight refuses: the regex is a keyword outside the grammar."""
    wire = replace(ap._to_anthropic_strict_schema(TOOL_SCHEMA), schema=WIRE_AS_SENT)
    problems = ap.claude_wire_problems(wire)
    assert any("pattern" in p for p in problems), problems


def test_the_wire_built_today_sends_no_regex_and_states_it():
    wire = ap._to_anthropic_strict_schema(TOOL_SCHEMA)
    assert not [path for path, node in _nodes(wire.schema) if "pattern" in node]
    # the regex was the verdict-row branches' discriminator: without it the union is a hole,
    # so the contract rides in the prompt (staging 2026-10-17 15:11: strict 0/2, schema-guided 2/2)
    problems = ap.claude_wire_problems(wire)
    assert problems == [
        "union branch discriminator unenforced: pattern at /properties/verdicts/items/anyOf/1/properties/claim_path",
        "union branch discriminator unenforced: maxItems at /properties/verdicts/items/anyOf/1/properties/source_ids",
    ], problems
    assert ap.output_mode_for(problems) == ap.SCHEMA_GUIDED_JSON
    lost = [(rule.path, rule.keyword, rule.value) for rule in wire.unenforced if rule.keyword == "pattern"]
    assert lost == [("/properties/verdicts/items/anyOf/1/properties/claim_path", "pattern", r"^statements\.disclosure_")], lost
    branch = wire.schema["properties"]["verdicts"]["items"]["anyOf"][1]["properties"]["claim_path"]
    assert "pattern=" in branch["description"], "the model still reads the rule the server grades"


def test_the_boot_preflight_compiles_the_verify_wire_every_job_dispatches():
    schemas = ap.stage_contract_schemas()
    branches = schemas["verify_complete_artifact"]["properties"]["verdicts"]["items"].get("anyOf")
    assert branches and len(branches) == 3, "the coverage wire's three verdict-row branches"
    problems = ap.stage_contract_problems()
    assert any(p.startswith("union branch discriminator unenforced") for p in problems["verify_complete_artifact"]), problems
    # the numeric shape is above the measured ceiling as well: stated at boot, served schema-guided
    assert any(p.startswith("grammar_properties=53") for p in problems["verify_complete_artifact:numeric"]), problems


def test_the_live_hole_a_supported_verdict_with_no_source_on_a_clinical_path():
    """Staging 2026-10-17 15:11, ledger rows 1854/1855 (strict grammar): rows the strict wire admits
    and the contract refuses. The wire built from the recorded contract still admits them (the
    grammar cannot carry the discriminator); the contract does not; so the call is schema-guided."""
    from jsonschema import Draft202012Validator
    from dataclasses import replace as _r
    wire = ap._to_anthropic_strict_schema(TOOL_SCHEMA)
    answer = {"contract_version": "rehab-llm-functions/2.3.0", "policy_version": "x", "verdicts": [
        {"claim_path": "uncertainty.0", "verdict": "SUPPORTED", "reason_codes": [], "source_ids": [], "repairable": False,
         "support_in_context": True, "repair_instruction": None, "requirement_state": "SUPPORTED", "associated_need_ids": []}]}
    assert Draft202012Validator(wire.schema).is_valid(answer), "the strict wire admits it (the hole)"
    assert not Draft202012Validator(TOOL_SCHEMA).is_valid(answer), "the contract refuses it"
    assert ap.output_mode_for(ap.claude_wire_problems(wire)) == ap.SCHEMA_GUIDED_JSON


def test_the_numeric_verify_shape_the_compiler_refused_is_refused_locally():
    wire = replace(ap._to_anthropic_strict_schema(TOOL_SCHEMA), schema=WIRE_NUMERIC)
    assert ap._grammar_properties(WIRE_NUMERIC) == 53
    assert ap.output_mode_for(ap.claude_wire_problems(wire)) == ap.SCHEMA_GUIDED_JSON
