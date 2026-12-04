"""Anthropic Messages adapter (Claude) with strict structured output.

Owner decision 2026-10-12: a registered, tier-aware Claude adapter. ASSESS and
VERIFY run on claude-sonnet-5-5, AUTHOR on claude-opus-5-5. It implements the
same `LLMProvider` contract as `openai_provider.OpenAILLMProvider`: one
schema-constrained JSON object per call, the request deadline, the measured
output ceiling, the wire spend reservation, usage and cost for the call ledger,
a degeneration watchdog on the stream, typed truncation, and a model-metadata
preflight that buys nothing. Primary only: it is selected by PLAN_LLM_PROVIDER
and never stands in for another vendor.

STRICT OUTPUT. The answer is constrained with `output_config.format`
(type json_schema), Anthropic's structured outputs. Its grammar enforces a
subset of JSON Schema (`_to_anthropic_strict_schema` names each keyword and its
source); a keyword outside it would be a 400, so it is removed from the WIRE
schema, written into the field's description, and returned in the list of
unenforced rules. The server still grades every answer against the ORIGINAL
request schema (candidate_recovery -> llm_functions.answer_schema_violations),
so an unenforced rule the model breaks is a technical stop, never an accepted
answer.

ONE BOUNDARY, ONE MECHANISM. The stage wire schemas are written once, in the
OpenAI strict dialect. This adapter COMPILES each to Claude's dialect
(`_to_anthropic_strict_schema`: a lossless equivalent whose admitted answers,
after the shared decode `_restore_strict_optional_omissions`, are the OpenAI
strict wire's; the contract-conformance harness runs on the compiled schema),
then CHECKS it (`claude_wire_problems`: documented limits, measured grammar
ceiling, keyword/enum/type validity). A schema the grammar cannot accept is
served schema-guided (`SCHEMA_GUIDED_JSON`: the contract in the cached system
block, the answer graded against the original contract) - decided at boot over
the three stage contracts (`preflight`) and before every dispatch, never refused.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

import anthropic as _anthropic
import jsonschema as _jsonschema

from app.core.config import get_settings
from app.features.plan_generation.application.context_estimator import (
    estimate as _estimate_context,
)
from app.features.plan_generation.application.ports import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
)
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    DegenerateOutputError,
    LLMPostprocessingError,
    ToolCallMissingError,
)
from app.features.plan_generation.infrastructure import real_api_gate
from app.features.plan_generation.infrastructure.llm_pricing import (
    INPUT_INCLUDES_CACHED_AND_WRITES,
    TokenRates,
    estimate_cost as _shared_estimate_cost,
    rates_or_default,
)
from app.features.plan_generation.infrastructure.openai_provider import (
    _DEGENERATE_WHITESPACE_RUN,
    _JSON_WHITESPACE,
    _MIN_RESPONSES_OUTPUT_TOKENS,
    _WIRE_OUTPUT_CAP,
    _close_settled_stream,
    _close_stream,
    _effective_deadline_s,
    _responses_total_output_budget,
    _restore_strict_optional_omissions,
    reserved_input_tokens,
)
from app.features.plan_generation.infrastructure.provider_observation import ProviderObservation

logger = logging.getLogger(__name__)

PROVIDER_NAME = "anthropic"

_OPUS = "claude-opus-5-5"
_SONNET = "claude-sonnet-5-5"

# The two output modes (see the note above _system_blocks): the contract on the
# wire as a grammar, or in the prompt with the answer graded locally.
STRICT_GRAMMAR = "strict_grammar"
SCHEMA_GUIDED_JSON = "schema_guided_json"

# Per-million-token pricing (USD): input, output, cache read, 5-minute cache
# write. Source: https://platform.claude.com/docs/en/about-claude/pricing
# (model pricing table, fetched 2026-10-12): Claude Opus 5.5 $4 input, $5 5m
# cache writes, $0.20 cache hits, $20 output; Claude Sonnet 5.5 $2 input, $2.50
# 5m cache writes, $0.10 cache hits, $10 output. Both models carry the full 1M
# context at standard pricing (no long-context surcharge, same page). The
# adapter writes 5-minute cache entries only, so the 1-hour write rate is not a
# column here. inference_geo is not sent (global routing, standard pricing).
_ANTHROPIC_PRICING: dict[str, TokenRates] = {
    _OPUS: TokenRates(4.0, 20.0, 0.20, 5.0),
    _SONNET: TokenRates(2.0, 10.0, 0.10, 2.50),
}
# An unpriced model is costed at the most expensive routed row, announced by
# rates_or_default: an unknown price must overstate, never understate.
_DEFAULT_ANTHROPIC_PRICING = _ANTHROPIC_PRICING[_OPUS]

# The routing tier the budget assigns (candidate_budget._BASE) -> model.
# ASSESS is "economy", VERIFY/repair/recheck "balanced": both claude-sonnet-5-5.
_ROUTING_MODELS = {
    "economy": _SONNET,
    "balanced": _SONNET,
    "frontier": _OPUS,
}
# Logical call 2 is pinned to Opus whatever its tier (owner decision), the way
# OPENAI_REHAB_AUTHOR_MODEL pins it on the OpenAI adapter.
_AUTHOR_STAGES = frozenset({"author_grounded_rehabilitation_plan"})
_AUTHOR_MODEL = _OPUS

# The engine's effort scale (candidate_budget.EFFORTS) onto output_config.effort
# (anthropic SDK 0.117.0 types/output_config_param.py: low|medium|high|xhigh|max).
# Sent explicitly on every call: claude-opus-5-5 defaults to "medium" and
# claude-sonnet-5-5 to "high" when it is omitted.
_EFFORTS = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}


def effort_seconds_by_stage() -> dict[str, dict[str, float]]:
    """Measured whole-call seconds per thinking effort, by stage, for this vendor's
    pinned models (settings.PLAN_V2_ANTHROPIC_AUTHOR_EFFORT_SECONDS; measured
    2026-10-17 on claude-opus-5-5). The budget bounds the author's effort by its
    deadline with it (candidate_budget.effort_within_deadline). Empty when the
    setting is empty or unparseable - then nothing is bounded, and the budget
    stays as it was."""
    from app.features.plan_generation.settings import get_plan_v2_settings

    settings = get_plan_v2_settings()
    low = float(getattr(settings, "PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_LOW", 0) or 0)
    medium = float(getattr(settings, "PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_MEDIUM", 0) or 0)
    high = float(getattr(settings, "PLAN_V2_ANTHROPIC_AUTHOR_SECONDS_HIGH", 0) or 0)
    tables: dict[str, dict[str, float]] = {}
    if low > 0:
        table = {"low": low, **({"medium": medium} if medium > 0 else {}), **({"high": high} if high > 0 else {})}
        tables.update({"author_grounded_rehabilitation_plan": table, "author_complete_plan_single_request": table})
    # ASSESS (measured 2026-10-17, see settings): the base effort is medium, the one that
    # reads every medicine and nearly every numeric sentence; the bound serves the highest
    # effort the stage deadline funds and records the cap.
    a_low = float(getattr(settings, "PLAN_V2_ANTHROPIC_ASSESS_SECONDS_LOW", 0) or 0)
    a_medium = float(getattr(settings, "PLAN_V2_ANTHROPIC_ASSESS_SECONDS_MEDIUM", 0) or 0)
    a_high = float(getattr(settings, "PLAN_V2_ANTHROPIC_ASSESS_SECONDS_HIGH", 0) or 0)
    if a_low > 0:
        tables["assess_patient_context"] = {"low": a_low, **({"medium": a_medium} if a_medium > 0 else {}), **({"high": a_high} if a_high > 0 else {})}
    return tables

# The stages whose ceilings are sized from the model's own output limit, the
# same set the OpenAI adapter treats as candidate stages.
_CANDIDATE_STAGES = frozenset(
    {
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
        "repair_rejected_artifact_paths",
        "recheck_repaired_artifact_paths",
        "translate_plan_presentations",
        "verify_plan_presentations",
    }
)


def routing_models() -> dict[str, str]:
    return dict(_ROUTING_MODELS)


def stage_models() -> dict[str, str]:
    """Stages pinned to a model whatever their tier."""
    return {stage: _AUTHOR_MODEL for stage in sorted(_AUTHOR_STAGES)}


def pricing_coverage(models: list[str]) -> dict[str, bool]:
    """Which of the given model ids have an EXPLICIT pricing row."""
    return {m: (m in _ANTHROPIC_PRICING) for m in models if m}


# ---------------------------------------------------------------------------
# Strict structured output: what Claude's grammar enforces
# ---------------------------------------------------------------------------
#
# MEASURED SOURCES (2026-10-12):
#  [D] https://platform.claude.com/docs/en/build-with-claude/structured-outputs
#      "JSON Schema limitations": supported - all basic types, enum (primitive
#      values), const, anyOf, allOf (not with $ref), $ref/$defs/definitions
#      (internal), default, required, additionalProperties false (required for
#      objects), string formats date-time/time/date/duration/email/hostname/uri/
#      ipv4/ipv6/uuid, array minItems 0 and 1 only. NOT supported - recursive
#      schemas, numerical constraints (minimum, maximum, multipleOf), string
#      constraints (minLength, maxLength), array constraints beyond minItems
#      0/1, additionalProperties other than false. "If you use an unsupported
#      feature, you'll receive a 400 error." Pattern: supported regex subset
#      (anchors, * + ? and simple {n,m}, [] . \d \w \s, groups); NOT
#      backreferences, lookaround, \b, large {n,m}. Enum/const capitalisation is
#      not guaranteed. Schema complexity limits per request: 24 optional
#      parameters, 16 parameters with union types (anyOf or type arrays).
#  [S] anthropic SDK 0.117.0 (requirements.txt pin) lib/_parse/_transform.py
#      `transform_schema`: keeps type, anyOf, allOf, $ref/$defs, enum,
#      description, title, properties, required, additionalProperties:false,
#      items, string format in the set above, minItems only when 0 or 1; moves
#      every other keyword into the description.
#
# Keywords the wire keeps because Claude enforces them [D][S]:
_STRUCTURAL = frozenset(
    {
        "type", "properties", "required", "items", "anyOf", "allOf", "$ref", "$defs",
        "definitions", "enum", "const", "description", "title",
    }
)
_SUPPORTED_STRING_FORMATS = frozenset(
    {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}
)
# Annotations that state no rule (removed, never reported as a lost rule).
# `default` is removed for parity with the OpenAI wire (it is a hint, not a
# constraint; the server never fills it in).
_ANNOTATIONS = frozenset({"default", "examples", "$comment", "$schema", "$id", "readOnly", "writeOnly"})

# The documented complexity limits [D] "Schema complexity limits", MEASURED live
# 2026-10-12 with synthetic schemas (claude-sonnet-5-5, max_tokens 64):
#   17 inline `anyOf` / 17 inline `type: [T, "null"]` parameters -> 400 "too many
#   parameters with union types (17 ...) (limit: 16 parameters with unions)"
#   (req_011CfxZMHckKfZSzBe6KZzVU, req_011CfxZNygYKeMQDncaF96N2);
#   25 inline optional parameters -> 400 "too many optional parameters (25) ...
#   (limit: 24)" (req_011CfxZMnpf7oz9iZBc3oqTH);
#   one `$defs` fragment holding a union, referenced 20 times -> 200
#   (req_011CfxZMLeKFaa9RqkJPtJkg); one holding an optional parameter, referenced
#   30 times -> 200 (req_011CfxZMpqiPVn68NGyyYPGb): a shared fragment is compiled,
#   and counted, once;
#   one `$defs` fragment holding 25 optional parameters, referenced once -> the
#   explicit counter does not look inside `$defs`, and grammar compilation ran
#   into the 180 s timeout: 400 "Schema is too complex." after 180.5 s
#   (req_011CfxZhvUMJFj5LDBDh81uo). So the limits measure real compilation cost
#   and `$defs` is no way around them: the adapter counts every fragment, inline
#   or shared, once (`_complexity`) and keeps that count inside both limits.
#   `{"type": ["string", "null"], "enum": [...]}` -> 400 "Enum value 'x' does not
#   match declared type '['string', 'null']'" (req_011CfxZNkTZAD3SiKm2Qfi2s);
#   `{"enum": ["x", "y", null]}` -> 200 (req_011CfxZNZZE99Ar8EacHTZHC);
#   `{"enum": [true, false, null]}` -> 200 (req_011CfxZwEe6YEzNJjCxkcLCt);
#   `{"type": ["string", "null"], "pattern": ...}` -> 200 (req_011CfxZhZ9wx7SQetTvPnV5h);
#   `{"$ref": ..., "description": ...}` -> 200 (req_011CfxZNnDj8hpWZAPfA9wKp).
#   MEASURED 2026-10-17 (claude-sonnet-5-5, max_tokens 16, the dispatched VERIFY wire of
#   staging ledger row 1850: 4,298 chars, 43 properties, 3 optional, 2 unions, one
#   `pattern` on the disclosure verdict branch): as sent -> 400 "Schema is too complex."
#   (req_011Cg7kU4FLy9QDntZo6M7MA; on the jobs themselves req_011Cg7k37uuFAruQyviZL6gp,
#   req_011Cg7k5E34N69p7QHdACAzk); the same wire without its `pattern` -> 200; the regex
#   moved to a top-level string -> 400; `^\S` there instead -> 400
#   (req_011Cg7m7oQvNDGPMTqDXaG9h); every other variant (no $defs, no minItems, all
#   required, no [true,false,null] enum, verdicts only) -> 400. The 2026-10-16 verify
#   calls that passed went to the OpenAI model; the same wire had never been accepted by
#   Claude (req_011Cg7mDZAq8EhWV6Rkbegmy, "The compiled grammar is too large"). So a
#   `pattern` is never sent: an unenforced rule the server grades (_strict_node).
OPTIONAL_PARAMETER_LIMIT = 24
UNION_PARAMETER_LIMIT = 16

_JSON_TYPES = {
    "null": lambda v: v is None,
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "string": lambda v: isinstance(v, str),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


@dataclass(frozen=True)
class UnenforcedRule:
    """One schema rule Claude's strict grammar does not enforce on the wire."""

    path: str
    keyword: str
    value: Any
    reason: str


@dataclass
class StrictWire:
    schema: dict[str, Any]
    unenforced: list[UnenforcedRule] = field(default_factory=list)
    # Counted over the schema as sent: every fragment once, inline or in $defs.
    optional_parameters: int = 0
    union_parameters: int = 0

    def exceeds_documented_limits(self) -> list[str]:
        over = []
        if self.optional_parameters > OPTIONAL_PARAMETER_LIMIT:
            over.append(f"optional_parameters={self.optional_parameters}>{OPTIONAL_PARAMETER_LIMIT}")
        if self.union_parameters > UNION_PARAMETER_LIMIT:
            over.append(f"union_parameters={self.union_parameters}>{UNION_PARAMETER_LIMIT}")
        return over


def _to_anthropic_strict_schema(value: Any) -> StrictWire:
    """Translate the engine's JSON Schema to Claude structured outputs.

    Never silently drops a rule. Every keyword the grammar does not enforce is
    (1) removed from the wire, because the API answers an unsupported keyword
    with a 400; (2) written into that node's description so the model is still
    told; (3) returned as an `UnenforcedRule` with its JSON pointer. The
    original schema is what the server grades the answer against.

    THE ADMITTED SET IS THE OPENAI STRICT WIRE'S. After the answer is decoded by
    the shared `_restore_strict_optional_omissions` (the OpenAI adapter's own
    decode), the answers this wire admits are exactly those the OpenAI strict
    wire (`_to_openai_strict_schema`) admits, which the contract-conformance
    harness proves the server accepts. Three lossless encodings keep it inside
    Claude's grammar and its complexity limits:

    * An optional property becomes REQUIRED wherever an explicit null says the
      same thing without a union of its own: the original admits null (null
      stays null, the OpenAI wire's reading); its schema is an enum, a const or
      a boolean (null joins the enum); it is already a union (null joins it); or
      it is a string/integer/number (`type: [T, "null"]`, one fragment every
      such field shares). That null means "omitted" and the decode removes it.
      Only an optional array or object, whose null would be a union of its own,
      stays optional: absent is what the OpenAI wire's null decodes to.
    * `enum` never sits under a type array (a 400): the enum alone, holding the
      values the declared types admit, is the same set.
    * A union or object fragment that occurs more than once is sent once, in
      `$defs`, and referenced; each site keeps its own description.
    """
    wire = StrictWire(schema={})
    root_validator = _jsonschema.Draft202012Validator(value) if isinstance(value, dict) else None
    translated = _strict_node(value, "", wire, root_validator)
    wire.schema = _share_repeated_fragments(translated) if isinstance(translated, dict) else translated
    wire.optional_parameters, wire.union_parameters = _complexity(wire.schema)
    return wire


def _strict_node(node: Any, path: str, wire: StrictWire, root_validator: Any) -> Any:
    if isinstance(node, list):
        return [_strict_node(item, f"{path}/{i}", wire, root_validator) for i, item in enumerate(node)]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    stated: list[str] = []

    def lose(keyword: str, raw: Any, reason: str) -> None:
        wire.unenforced.append(UnenforcedRule(path or "/", keyword, raw, reason))
        stated.append(f"{keyword}={json.dumps(raw, ensure_ascii=False, sort_keys=True)}")

    for key, raw in node.items():
        if key == "properties" and isinstance(raw, dict):
            out[key] = {
                name: _strict_node(child, f"{path}/properties/{name}", wire, root_validator)
                for name, child in raw.items()
            }
        elif key in ("$defs", "definitions") and isinstance(raw, dict):
            out[key] = {
                name: _strict_node(child, f"{path}/{key}/{name}", wire, root_validator)
                for name, child in raw.items()
            }
        elif key in ("items", "anyOf", "allOf"):
            out[key] = _strict_node(raw, f"{path}/{key}", wire, root_validator)
        elif key in _STRUCTURAL:
            out[key] = raw
        elif key == "oneOf" and isinstance(raw, list):
            # Not a supported keyword [D]; anyOf keeps every branch but loses
            # the "exactly one" exclusivity, which the server still grades.
            out["anyOf"] = _strict_node(raw, f"{path}/oneOf", wire, root_validator)
            lose("oneOf", "exactly-one", "oneOf is not supported; sent as anyOf (exclusivity unenforced)")
        elif key == "pattern":
            # NOT sent. MEASURED 2026-10-17 (claude-sonnet-5-5): the dispatched VERIFY
            # wire with its one regex is refused 400 "Schema is too complex."
            # (req_011Cg7kU4FLy9QDntZo6M7MA); the same wire without it is accepted; a
            # trivial `^\S` on a top-level string is refused the same way
            # (req_011Cg7m7oQvNDGPMTqDXaG9h). The server grades the regex on the
            # original contract; the model reads it in the description (below).
            lose(key, raw, "regex: refused by the grammar compiler on the dispatched contracts [measured 2026-10-17]")
        elif key == "format":
            if raw in _SUPPORTED_STRING_FORMATS:
                out[key] = raw
            else:
                lose(key, raw, "string format outside the supported set [D][S]")
        elif key == "minItems":
            if raw in (0, 1):
                out[key] = raw
            else:
                lose(key, raw, "array minItems other than 0/1 is not supported [D][S]")
        elif key == "additionalProperties":
            if raw is not False:
                lose(key, raw, "additionalProperties other than false is not supported [D]")
        elif key in _ANNOTATIONS:
            continue
        else:
            lose(key, raw, "keyword not enforced by Claude structured outputs [D][S]")

    if "enum" in out and "type" in out:
        # The API refuses an enum under a type array (measured above). The enum
        # values the declared type(s) admit ARE the admitted set: send them alone.
        kinds = out["type"] if isinstance(out["type"], list) else [out["type"]]
        out["enum"] = [v for v in out["enum"] if any(_JSON_TYPES.get(k, lambda _: False)(v) for k in kinds)]
        if isinstance(out["type"], list):
            del out["type"]

    is_object = out.get("type") == "object" or "properties" in out or (
        isinstance(out.get("type"), list) and "object" in out["type"]
    )
    if is_object:
        if "properties" not in node and node.get("additionalProperties") is not False and not any(
            rule.path == (path or "/") and rule.keyword == "additionalProperties" for rule in wire.unenforced
        ):
            # A free-form object: Claude requires additionalProperties false [D], so the
            # wire admits only {} here. Stated, never silently narrowed.
            lose("additionalProperties", None, "free-form object: the wire admits only {} [D]")
        out["additionalProperties"] = False
        _require_with_explicit_null(node, out, root_validator)
    if stated:
        note = "Server-enforced constraints: " + "; ".join(stated) + "."
        description = out.get("description")
        out["description"] = f"{description}\n\n{note}" if description else note
    return out


def _require_with_explicit_null(node: dict[str, Any], out: dict[str, Any], root_validator: Any) -> None:
    """Make an optional property required wherever an explicit null encodes it losslessly.

    The decode (`_restore_strict_optional_omissions`, shared with the OpenAI
    adapter) removes a null exactly where the ORIGINAL property is optional and
    does not admit null, and keeps it where the original admits null. The test
    below is the decode's own (`validator.evolve(schema=child).is_valid(None)`
    over the original schema), so wire and decode agree by construction.
    """
    properties = out.get("properties")
    source = node.get("properties")
    if not isinstance(properties, dict) or not isinstance(source, dict) or root_validator is None:
        return
    required = list(node.get("required") or [])
    added = []
    for name, child in properties.items():
        if name in required:
            continue
        if root_validator.evolve(schema=source[name]).is_valid(None):
            added.append(name)  # the original admits null: null stays null, as on the OpenAI wire
            continue
        nullable = _with_null(child)
        if nullable is not None:
            properties[name] = nullable
            added.append(name)
    if added:
        out["required"] = [*required, *added]


def _with_null(node: Any) -> dict[str, Any] | None:
    """`node` admitting null as well and nothing else, or None when that needs a union of its own."""
    if not isinstance(node, dict) or "$ref" in node or "allOf" in node:
        return None
    if "enum" in node:
        values = list(node["enum"])
        rest = {key: value for key, value in node.items() if key not in ("enum", "type")}
        return {**rest, "enum": values if None in values else [*values, None]}
    if "const" in node:
        rest = {key: value for key, value in node.items() if key not in ("const", "type")}
        return {**rest, "enum": [node["const"]] if node["const"] is None else [node["const"], None]}
    if "anyOf" in node:
        return {**node, "anyOf": [*node["anyOf"], {"type": "null"}]}
    kind = node.get("type")
    if isinstance(kind, list):
        return {**node, "type": [*kind, "null"]}
    if kind == "boolean":
        rest = {key: value for key, value in node.items() if key != "type"}
        return {**rest, "enum": [True, False, None]}
    if kind in ("string", "integer", "number"):
        return {**node, "type": [kind, "null"]}
    return None


_SITE_KEYS = ("description", "title")


def _is_counted_fragment(node: dict[str, Any]) -> bool:
    return "anyOf" in node or isinstance(node.get("type"), list) or isinstance(node.get("properties"), dict)


def _fragment_key(node: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in node.items() if k not in _SITE_KEYS}, sort_keys=True, ensure_ascii=False)


def _children(node: dict[str, Any]):
    for key, value in node.items():
        if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
            yield from (child for child in value.values() if isinstance(child, dict))
        elif key in ("items", "anyOf", "allOf"):
            if isinstance(value, dict):
                yield value
            elif isinstance(value, list):
                yield from (child for child in value if isinstance(child, dict))


def _share_repeated_fragments(schema: dict[str, Any]) -> dict[str, Any]:
    """Send each repeated union/object fragment once, in `$defs`, and reference it.

    Identity is the fragment without its site's description/title, which stay at
    the reference. Names follow one fixed traversal order, so a stage schema
    always yields byte-identical wire bytes (prompt caching depends on it).
    """
    seen: Counter[str] = Counter()

    def count(node: dict[str, Any], top: bool) -> None:
        if not top and _is_counted_fragment(node):
            seen[_fragment_key(node)] += 1
        for child in _children(node):
            count(child, False)

    count(schema, True)
    existing = set(schema.get("$defs") or {})
    names: dict[str, str] = {}
    shared: dict[str, Any] = {}

    def rewrite(node: Any, top: bool) -> Any:
        if isinstance(node, list):
            return [rewrite(item, False) for item in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
                out[key] = {name: rewrite(child, False) for name, child in value.items()}
            elif key in ("items", "anyOf", "allOf"):
                out[key] = rewrite(value, False)
            else:
                out[key] = value
        if top or not _is_counted_fragment(node) or seen[_fragment_key(node)] < 2:
            return out
        key = _fragment_key(node)
        if key not in names:
            name = f"w{len(names) + 1}"
            while name in existing:
                name = f"_{name}"
            names[key] = name
            shared[name] = {k: v for k, v in out.items() if k not in _SITE_KEYS}
        ref = {"$ref": f"#/$defs/{names[key]}"}
        ref.update({k: node[k] for k in _SITE_KEYS if k in node})
        return ref

    out = rewrite(schema, True)
    if shared:
        out["$defs"] = {**(out.get("$defs") or {}), **shared}
    return out


def _complexity(schema: Any) -> tuple[int, int]:
    """(optional parameters, union parameters) of the schema as sent, every fragment once.

    Walks the inline tree and each `$defs` entry once, never through a `$ref`: a
    shared fragment is compiled once (measured above). The API's own counter,
    which skips `$defs`, is not what bounds compilation, so it is not mirrored.
    """
    optional = unions = 0

    def walk(node: Any) -> None:
        nonlocal optional, unions
        if not isinstance(node, dict):
            return
        properties = node.get("properties")
        if isinstance(properties, dict):
            required = set(node.get("required") or [])
            optional += sum(1 for name in properties if name not in required)
        if "anyOf" in node or isinstance(node.get("type"), list):
            unions += 1
        for child in _children(node):
            walk(child)

    walk(schema)
    return optional, unions


# The compiled-grammar size ceiling. Not a documented number: [D] says only that
# "additional internal limits on the compiled grammar size" exist beyond the
# explicit ones. MEASURED live 2026-10-12, one object of N required string
# properties (claude-sonnet-5-5): N=60 200 (req_011Cfxaefoq15QdQ1QLKDrxw),
# N=64 200 (req_011CfxapzqbbGjYZ3TbzJJ6S), N=70 200 (req_011Cfxaqsco5dEdk4wFkGnkw),
# N=80 400 "The compiled grammar is too large, which would cause performance
# issues" (req_011Cfxam5BvYR8bqZna3ijhH), N=100/120/240 400; claude-opus-5-5
# N=120 400 (req_011Cfxak916G3UqcgEtVxNHf); a strict TOOL with N=80 400
# (req_011Cfxarkq36BRS6USs2ZnJP, the same compiler); property-name length does
# not matter (N=60 with 30-character names 200, req_011CfxakB3cbcc1FQDi5uefu);
# sharing does (6 arrays x 15 properties inline 400, req_011CfxafywWYEAYA5JJek2X9;
# the same through one $defs entry 200, req_011Cfxam9GzK24sg9jT8uhND).
# Optional parameters, unions and patterns cost more per property (an ASSESS
# subset of 46 properties with 12 optional was refused). So: a schema with at
# least this many grammar properties (inline, plus each $defs entry once) is
# refused by the API; below it, only the live API decides.
# MEASURED 2026-10-17 on the DISPATCHED verify shapes (claude-sonnet-5-5, max_tokens 16, no
# regex on the wire): the coverage wire with four presentations, 43 grammar properties ->
# 200; the same with numeric fidelity, 53 properties, 4 optional, 2 unions -> 400 "The
# compiled grammar is too large" (req_011Cg7pUr9p3qztMRLPvy4QE; one, two and three
# presentations the same count and the same 400: req_011Cg7pacyj1BrQJmo2T13qE,
# req_011Cg7paeKpvVFrZRY4UPd1T, req_011Cg7pafdxEL9E8HtTETpXM). The count is shape-blind
# (the flat 70 of 2026-10-12 passed), so the ceiling is the lowest count refused, and the
# live compiler's own refusal is answered below (_call_with_observation): a strict request
# it refuses with an unbilled 400 is served once schema-guided, never predicted twice.
GRAMMAR_PROPERTY_CEILING = 53

_WIRE_KEYWORDS = _STRUCTURAL | {"additionalProperties", "format", "minItems"}


def _grammar_properties(schema: Any) -> int:
    """Object properties of the schema as sent: inline, plus each `$defs` entry once."""
    total = 0

    def walk(node: Any) -> None:
        nonlocal total
        if not isinstance(node, dict):
            return
        if isinstance(node.get("properties"), dict):
            total += len(node["properties"])
        for child in _children(node):
            walk(child)

    walk(schema)
    return total


def claude_wire_problems(wire: StrictWire) -> list[str]:
    """Every reason known locally that the API refuses this wire schema (no request made).

    An empty list is no promise: below the measured ceiling the live API decides.

    The documented limits, the measured grammar-size ceiling, and validity:
    no keyword outside the grammar, no enum under a type array, every enum
    value of its declared type, every object closed, minItems only 0/1, every
    `$ref` resolvable in `$defs`.
    """
    problems = wire.exceeds_documented_limits()
    schema = wire.schema
    properties = _grammar_properties(schema)
    if properties >= GRAMMAR_PROPERTY_CEILING:
        problems.append(f"grammar_properties={properties}>={GRAMMAR_PROPERTY_CEILING}")
    # A UNION WHOSE BRANCH DISCRIMINATOR THE GRAMMAR CANNOT CARRY IS NO UNION. The verify
    # contract tells its three verdict-row branches apart by a regex on claim_path; Claude
    # refuses any `pattern` (MEASURED 2026-10-17 above), and without it the wire admits a
    # SUPPORTED verdict with no source on any path. Staging 2026-10-17 15:11 (candidate 28):
    # the two strict-grammar verifies (jobs c7c1decf, 522998e0) answered exactly that on
    # `uncertainty.0`, `plan_metadata.post_discharge_cap_weeks`, `omitted_sections` and the
    # server refused them (MODEL_OUTPUT_UNUSABLE); the two schema-guided verifies (jobs
    # 853398da, 1a956aa8) were graded clean. Such a contract rides in the prompt and is
    # graded against the original, never served to the grammar as a hole.
    problems.extend(_unenforced_branch_discriminators(wire))
    defs = schema.get("$defs") if isinstance(schema, dict) else None
    defs = defs if isinstance(defs, dict) else {}
    found: list[str] = []

    def walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        extra = sorted(set(node) - _WIRE_KEYWORDS)
        if extra:
            found.append(f"{path or '/'}: keywords outside the grammar {extra}")
        kind = node.get("type")
        if "enum" in node and kind is not None:
            if isinstance(kind, list):
                found.append(f"{path or '/'}: enum under a type array")
            elif any(not _JSON_TYPES.get(kind, lambda _: False)(value) for value in node["enum"]):
                found.append(f"{path or '/'}: enum value outside its declared type {kind!r}")
        if (kind == "object" or "properties" in node) and node.get("additionalProperties") is not False:
            found.append(f"{path or '/'}: object without additionalProperties false")
        if "minItems" in node and node["minItems"] not in (0, 1):
            found.append(f"{path or '/'}: minItems {node['minItems']}")
        ref = node.get("$ref")
        if ref is not None and not (isinstance(ref, str) and ref.startswith("#/$defs/") and ref[8:] in defs):
            found.append(f"{path or '/'}: unresolved $ref {ref!r}")
        for key, value in node.items():
            if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
                for name, child in value.items():
                    walk(child, f"{path}/{key}/{name}")
            elif key in ("items", "anyOf", "allOf"):
                for i, child in enumerate(value if isinstance(value, list) else [value]):
                    walk(child, f"{path}/{key}" + (f"/{i}" if isinstance(value, list) else ""))

    walk(schema, "")
    return problems + found


def _unenforced_branch_discriminators(wire: StrictWire) -> list[str]:
    """Unenforced rules that tell a union's branches apart: a rule that is not identical in
    every branch of the same `anyOf` (a `pattern` on one branch's claim_path, `maxItems 0` on
    one branch's source_ids). A rule every branch shares (claim_path minLength 1) is not a
    discriminator: losing it changes no branch choice."""
    by_union: dict[str, dict[tuple[str, str], dict[int, Any]]] = {}
    for rule in wire.unenforced:
        head, sep, tail = rule.path.partition("/anyOf/")
        if not sep:
            continue
        index, _, suffix = tail.partition("/")
        if not index.isdigit():
            continue
        by_union.setdefault(head, {}).setdefault((suffix, rule.keyword), {})[int(index)] = json.dumps(rule.value, sort_keys=True)
    found: list[str] = []
    sizes = _union_sizes(wire.schema)
    for head, rules in sorted(by_union.items()):
        count = sizes.get(head, 0)
        for (suffix, keyword), values in sorted(rules.items()):
            if len(values) < count or len(set(values.values())) > 1:
                where = ", ".join(f"{head}/anyOf/{i}/{suffix}" for i in sorted(values))
                found.append(f"union branch discriminator unenforced: {keyword} at {where}")
    return found


def _union_sizes(schema: Any) -> dict[str, int]:
    """{JSON-pointer path of every node carrying anyOf: its branch count}, built by walking the schema."""
    sizes: dict[str, int] = {}

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            branches = node.get("anyOf")
            if isinstance(branches, list):
                sizes[path] = len(branches)
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}/{index}")

    walk(schema, "")
    return sizes


def stage_contract_problems() -> dict[str, list[str]]:
    """The fit check over the three stages' contract schemas, as this adapter compiles them.

    Run by `preflight` (boot): a stage whose contract Claude cannot accept fails
    the provider closed with a typed configuration result before any paid call.
    The dispatched schema of a job (the contract narrowed to its case) is
    checked again before every request (`_call_with_observation`).
    """
    return {stage: claude_wire_problems(_to_anthropic_strict_schema(schema)) for stage, schema in stage_contract_schemas().items()}


def stage_contract_schemas() -> dict[str, Any]:
    """The three stage contracts in the shape every job dispatches.

    VERIFY is the coverage wire (recommendation_coverage.wire_coverage_schema: the three
    verdict-row branches every job sends, pipeline/verification.py), not the bare
    contract: the boot preflight compiled the bare one and passed while every dispatched
    verify was refused (staging 2026-10-17, two jobs).
    """
    from app.features.plan_generation.application.llm_functions import (
        ARTIFACT_VERIFICATION_SCHEMA,
        GROUNDED_REHAB_PLAN_SCHEMA,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )
    from app.features.plan_generation.application.recommendation_coverage import wire_coverage_schema
    from app.features.plan_generation.infrastructure.verdict_wire import encoded_schema

    from app.features.plan_generation.application.pipeline.verification import with_presentation_fidelity

    verify = wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA)
    presentations = ["en", "ru", "uz", "uz-cyrl"]
    numeric = with_presentation_fidelity(verify, presentations, include_numeric=True)
    return {
        "assess_patient_context": PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
        "author_grounded_rehabilitation_plan": GROUNDED_REHAB_PLAN_SCHEMA,
        "verify_complete_artifact": encoded_schema(verify) or verify,
        # The largest shape a job dispatches: four presentations with numeric fidelity.
        "verify_complete_artifact:numeric": encoded_schema(numeric) or numeric,
    }


# ---------------------------------------------------------------------------
# The adapter
# ---------------------------------------------------------------------------


@dataclass
class _Message:
    """The streamed Message, accumulated from its events (SDK raw events)."""

    model: str
    id: str | None = None
    text_parts: list[str] = field(default_factory=list)
    stop_reason: str | None = None
    refusal_category: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    thinking_tokens: int = 0
    service_tier: str | None = None
    completed: bool = False
    # Read by ProviderObservation.returned, as on an SDK response object.
    _request_id: str | None = None

    @property
    def text(self) -> str:
        return "".join(self.text_parts)

    def absorb_usage(self, usage: Any) -> None:
        for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            value = getattr(usage, name, None)
            if type(value) is int and value >= 0:
                setattr(self, name, value)
        details = getattr(usage, "output_tokens_details", None)
        thinking = getattr(details, "thinking_tokens", None)
        if type(thinking) is int and thinking >= 0:
            self.thinking_tokens = thinking


def _int(value: Any) -> int:
    return value if type(value) is int and value >= 0 else 0


class AnthropicLLMProvider(LLMProvider):
    """Plan-generation LLM provider over the Anthropic Messages API."""

    provider_name = PROVIDER_NAME

    def __init__(
        self,
        *,
        client: Any | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        resolved_key = api_key or settings.ANTHROPIC_API_KEY
        if not resolved_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured")
        # max_retries=0: retries are owned by the application (C2), never
        # stacked invisibly inside the SDK.
        workspace = getattr(settings, "ANTHROPIC_WORKSPACE_ID", "")
        options = {"default_headers": {"anthropic-workspace-id": workspace}} if workspace else {}
        self._client = client or _anthropic.AsyncAnthropic(api_key=resolved_key, max_retries=0, **options)
        self._model = model or _SONNET
        if timeout_seconds is None:
            from app.features.plan_generation.application.dispatch_budget import (
                generation_deadline_seconds,
            )

            ceiling = float(generation_deadline_seconds())
            configured = getattr(settings, "LLM_TIMEOUT_CLAUDE", None)
            if isinstance(configured, (int, float)) and not isinstance(configured, bool) and configured > 0:
                ceiling = min(ceiling, float(configured))
            timeout_seconds = ceiling
        self._timeout = float(timeout_seconds)

    # -- identity -----------------------------------------------------------

    def routed_models(self) -> list[str]:
        models = list(dict.fromkeys(_ROUTING_MODELS.values()))
        if _AUTHOR_MODEL not in models:
            models.append(_AUTHOR_MODEL)
        return models

    def authoring_model(self) -> str:
        return _AUTHOR_MODEL

    def author_model_fixed(self) -> bool:
        """AUTHOR is pinned to Opus, so a complexity tier step buys nothing (LM-4)."""
        return True

    def provider_contract(self) -> dict[str, Any]:
        routes = routing_models()
        models = self.routed_models()
        return {
            "provider": PROVIDER_NAME,
            "routing_models": routes,
            "stage_models": stage_models(),
            "pricing_covers": pricing_coverage(models),
        }

    def model_for(self, req: LLMRequest) -> str:
        if req.generation_stage in _AUTHOR_STAGES:
            return _AUTHOR_MODEL
        return _ROUTING_MODELS.get(req.routing_tier or "", self._model)

    # -- preflight ----------------------------------------------------------

    async def preflight(self) -> dict[str, Any]:
        """Validate the key and EVERY routed model via GET /v1/models/{id}; bills nothing."""
        started = time.monotonic()
        models = self.routed_models()
        base: dict[str, Any] = {"provider": PROVIDER_NAME, "model": ",".join(models)}

        def done(ok: bool, transient: bool, error_type: str | None, message: str) -> dict[str, Any]:
            return {
                **base,
                "ok": ok,
                "transient": transient,
                "error_type": error_type,
                "message": message[:300] if message else "",
                "latency_ms": int((time.monotonic() - started) * 1000),
            }

        try:
            from app.features.plan_generation.settings import get_plan_v2_settings

            timeout_s = float(get_plan_v2_settings().PLAN_V2_PREFLIGHT_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 — never let a settings problem block boot
            timeout_s = 20.0

        # Local and deterministic, before any request: a stage contract Claude's
        # grammar cannot accept is served schema-guided (SCHEMA_GUIDED_JSON above);
        # the preflight names those stages so the boot record states the mode.
        guided = sorted(stage for stage, found in stage_contract_problems().items() if found)
        base["schema_guided_json_stages"] = guided
        real_api_gate.check(PROVIDER_NAME, "preflight")
        client = self._client.with_options(timeout=timeout_s, max_retries=0)
        model = ""
        try:
            for model in models:
                await client.models.retrieve(model)
            return done(True, False, None, "ok" + (f"; schema_guided_json: {', '.join(guided)}" if guided else ""))
        except (_anthropic.AuthenticationError, _anthropic.PermissionDeniedError) as e:
            return done(False, False, "auth", str(e))
        except _anthropic.NotFoundError as e:
            return done(False, False, "model_not_found", f"{model}: {e}")
        except (_anthropic.BadRequestError, _anthropic.UnprocessableEntityError) as e:
            from app.services.llm_error_classifier import account_cannot_pay

            if account_cannot_pay(e):
                return done(False, False, "account_unavailable", str(e))
            return done(False, False, "bad_request", f"{model}: {e}")
        except (
            _anthropic.RateLimitError,
            _anthropic.InternalServerError,
            _anthropic.OverloadedError,
            _anthropic.ServiceUnavailableError,
            _anthropic.APITimeoutError,
            _anthropic.APIConnectionError,
        ) as e:
            from app.services.llm_error_classifier import account_cannot_pay

            if account_cannot_pay(e):
                return done(False, False, "account_unavailable", str(e))
            return done(False, True, "transient_upstream", str(e))
        except Exception as e:  # noqa: BLE001 — unknown failure must not block a boot
            return done(False, True, "unknown", f"{type(e).__name__}: {e}")

    # -- one call -----------------------------------------------------------

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        observation = ProviderObservation()
        try:
            result = await self._call_with_observation(req, observation)
        except BaseException as error:
            error.provider_observation = observation.finish()
            raise
        return replace(result, provider_observation=observation.finish())

    def request_kwargs(
        self, req: LLMRequest, *, model: str, max_tokens: int, wire: StrictWire, deadline_s: float,
        output_mode: str = STRICT_GRAMMAR,
    ) -> dict[str, Any]:
        """The exact Messages request (no network). Public for the conformance tests."""
        effort = _EFFORTS.get(req.thinking_effort or "medium")
        if effort is None:
            raise ValueError(f"Unsupported thinking effort {req.thinking_effort!r} for {PROVIDER_NAME}")
        if output_mode == SCHEMA_GUIDED_JSON:
            # The contract rides in the prompt and the answer is graded locally.
            system = _system_blocks(_with_schema_guidance(req.system, req.tool_schema))
            output_config: dict[str, Any] = {"effort": effort}
        elif output_mode == STRICT_GRAMMAR:
            system = _system_blocks(req.system)
            output_config = {"effort": effort, "format": {"type": "json_schema", "schema": wire.schema}}
        else:
            raise ValueError(f"Unknown output mode {output_mode!r} for {PROVIDER_NAME}")
        return dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": req.user_message}],
            thinking={"type": "adaptive"},
            output_config=output_config,
            timeout=deadline_s,
        )

    async def _call_with_observation(
        self, req: LLMRequest, observation: ProviderObservation
    ) -> LLMResponse:
        t0 = observation.start
        from .verdict_wire import InvalidVerdictWire, compact_request, decode_response

        req, compact_verdicts = compact_request(req)
        deadline_s = _effective_deadline_s(req.deadline_s, self._timeout)
        model = self.model_for(req)
        wire = _to_anthropic_strict_schema(req.tool_schema)
        if wire.unenforced:
            counts: dict[str, int] = {}
            for rule in wire.unenforced:
                counts[rule.keyword] = counts.get(rule.keyword, 0) + 1
            logger.info(
                "anthropic_strict_schema_unenforced stage=%s rules=%s",
                req.generation_stage,
                ",".join(f"{k}:{v}" for k, v in sorted(counts.items())),
            )
        problems = claude_wire_problems(wire)
        output_mode = output_mode_for(problems)
        observation.data["output_mode"] = output_mode
        if problems:
            # The grammar cannot take this contract (measured, see STRICT_GRAMMAR
            # above): the contract rides in the prompt and the answer is graded
            # against it locally. Never a 400, never a retry, never another vendor.
            logger.info(
                "anthropic_schema_guided_json stage=%s optional=%d unions=%d %s",
                req.generation_stage,
                wire.optional_parameters,
                wire.union_parameters,
                " | ".join(problems)[:600],
            )

        from app.features.plan_generation.application.context_estimator import limits_for

        candidate_stage = req.generation_stage in _CANDIDATE_STAGES
        wire_cap = limits_for(model).max_output if candidate_stage else _WIRE_OUTPUT_CAP
        output_budget = _responses_total_output_budget(req.max_output_tokens)
        if candidate_stage:
            output_budget = min(max(req.max_output_tokens, _MIN_RESPONSES_OUTPUT_TOKENS) * 2, wire_cap)
        effort = req.thinking_effort or "medium"
        # The schema the request carries: the grammar wire, or the original
        # contract when it rides in the prompt (the estimator counts it either way).
        schema_sent = req.tool_schema if output_mode == SCHEMA_GUIDED_JSON else wire.schema

        def measure(request: LLMRequest):
            return _estimate_context(
                stage=getattr(request, "generation_stage", None),
                model=model,
                system_blocks=request.system,
                user_message=request.user_message,
                tool_schema=schema_sent,
                visible_need=request.max_output_tokens,
                wire_cap=wire_cap,
                reasoning_effort=effort,
            )

        est = measure(req)
        logger.info("llm_context_estimate %s", est.as_log_fields())
        if not est.fits:
            from app.features.plan_generation.application.candidate_recovery import lossless_request

            compact = lossless_request(req)
            if compact.user_message != req.user_message:
                req = compact
                est = measure(req)
                logger.info("llm_context_lossless_compaction %s", est.as_log_fields())
        if not est.fits:
            raise ContextOverflowError(
                est.refusal_reason or "request does not fit the model window",
                stage=str(getattr(req, "generation_stage", "") or ""),
                input_tokens=est.input_tokens,
                output_ceiling=est.output_ceiling,
                limit_tokens=est.input_limit_with_headroom,
            )
        # Claude's max_tokens includes adaptive thinking, so the reasoning-
        # inclusive ceiling is the wire value, exactly as on Responses.
        output_budget = est.output_ceiling if candidate_stage else max(output_budget, est.output_ceiling)
        sdk_kwargs = self.request_kwargs(
            req, model=model, max_tokens=output_budget, wire=wire, deadline_s=deadline_s,
            output_mode=output_mode,
        )

        from app.features.plan_generation.infrastructure.wire_spend_budget import (
            GenerationSpendCapReached,
            reserve_wire_budget,
        )

        if model not in _ANTHROPIC_PRICING:
            raise GenerationSpendCapReached("Model pricing is not configured; no budget can be reserved")
        # The reservation is the engine's own o200k count of the request. Claude
        # tokenises differently; a call billed above it is logged below
        # (input_reservation_exceeded), never hidden.
        reserved_input = reserved_input_tokens(est.input_tokens)
        await reserve_wire_budget(
            input_tokens=reserved_input,
            output_tokens=output_budget,
            cost_usd=str(_estimate_cost(model, reserved_input, output_budget, 0)),
            model=model,
        )
        stage_name = str(getattr(req, "generation_stage", None) or "")
        observation.enter(sdk_kwargs)
        settled_streams: list[Any] = []

        async def dispatch(kwargs: dict[str, Any]) -> Any:
            remaining = max(1.0, deadline_s - (time.monotonic() - t0))
            return await asyncio.wait_for(
                self._stream_message(
                    kwargs, observation, model=model, stage=stage_name, started=t0, settled_streams=settled_streams,
                ),
                timeout=remaining,
            )

        try:
            try:
                try:
                    message = await dispatch(sdk_kwargs)
                except _anthropic.APIStatusError as refusal:
                    from app.services.llm_error_classifier import account_cannot_pay

                    # Only a request-shape refusal: an account that cannot pay (400 "credit
                    # balance is too low") stays its own typed failure.
                    if output_mode != STRICT_GRAMMAR or refusal.status_code != 400 or account_cannot_pay(refusal, structured_only=True):
                        raise
                    # The grammar compiler refused a shape the local oracle admitted
                    # (MEASURED 2026-10-17: the dispatched numeric VERIFY wire, 53
                    # properties, "The compiled grammar is too large",
                    # req_011Cg7pUr9p3qztMRLPvy4QE; with its regex, "Schema is too
                    # complex.", req_011Cg7kU4FLy9QDntZo6M7MA). A 400 is unbilled and
                    # generated nothing: the ONE logical call is served once schema-guided
                    # (the contract in the prompt, the answer graded locally, GRAMMAR_PROPERTY_CEILING
                    # above) — never a second grammar attempt, never another vendor. Said in
                    # the observation (output_mode, grammar_refused_request_id) and the log.
                    observation.raised(refusal)
                    logger.warning(
                        "anthropic_grammar_refused_served_schema_guided stage=%s request_id=%s message=%s",
                        stage_name, refusal.request_id, str(refusal)[:200],
                    )
                    output_mode = SCHEMA_GUIDED_JSON
                    observation.data["output_mode"] = output_mode
                    observation.data["grammar_refused_request_id"] = refusal.request_id
                    sdk_kwargs = self.request_kwargs(
                        req, model=model, max_tokens=output_budget, wire=wire,
                        deadline_s=max(1.0, deadline_s - (time.monotonic() - t0)), output_mode=output_mode,
                    )
                    observation.enter(sdk_kwargs)
                    message = await dispatch(sdk_kwargs)
            except BaseException as error:
                observation.raised(error)
                if isinstance(error, _anthropic.APIStatusError) and error.status_code in (400, 422):
                    # The vendor's words for a rejected request, in the operator log only
                    # (staging 2026-10-17: two verify 400s, "Schema is too complex.", were
                    # recorded nowhere; the observation keeps the status and kind).
                    logger.warning(
                        "anthropic_request_rejected stage=%s status=%s request_id=%s message=%s",
                        getattr(req, "generation_stage", None), error.status_code, error.request_id,
                        str(error)[:200],
                    )
                raise
            finally:
                for settled in settled_streams:
                    await _close_settled_stream(settled)
            observation.returned(message)
        except (asyncio.TimeoutError, TimeoutError, _anthropic.APITimeoutError) as e:
            elapsed = time.monotonic() - t0
            logger.warning(
                "%s messages deadline exceeded model=%s stage=%s deadline_s=%.0f elapsed_s=%.1f",
                type(self).__name__,
                model,
                getattr(req, "generation_stage", None),
                deadline_s,
                elapsed,
            )
            timeout_error = TimeoutError(
                f"{type(self).__name__} generation exceeded per-call deadline of {deadline_s:.0f}s"
            )
            timeout_error.deadline_ceiling_reached = deadline_s >= self._timeout
            timeout_error.effective_deadline_s = deadline_s
            raise timeout_error from e

        # Normalised to the engine's ledger convention (the OpenAI one):
        # input_tokens is the WHOLE prompt, cache reads and writes included.
        # Anthropic reports `input_tokens` EXCLUDING both (llm_pricing
        # INPUT_EXCLUDES_CACHED), so the three are added here once.
        cached = message.cache_read_input_tokens
        written = message.cache_creation_input_tokens
        total_input = message.input_tokens + cached + written
        billed = {
            "input_tokens": total_input,
            "output_tokens": message.output_tokens,
            "cached_tokens": cached,
            "cache_creation_tokens": written,
            "reasoning_tokens": message.thinking_tokens,
            "estimated_cost_usd": _estimate_cost(
                model, total_input, message.output_tokens, cached, cache_write_tokens=written
            ),
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "model": message.model or model,
            "provider": PROVIDER_NAME,
        }
        if message.stop_reason == "max_tokens":
            err = ToolCallMissingError(
                "Anthropic Messages API exhausted its thinking-inclusive "
                f"{output_budget}-token ceiling (max_tokens) for {req.tool_name!r}; completed "
                "work was not discarded by an identical restart",
                code="LLM_TRUNCATED",
            )
            err.usage = billed
            err.output_ceiling = int(output_budget)
            err.model_output_limit = int(wire_cap)
            err.response_artifact = {"truncated": True, "partial_output_text": message.text}
            raise err
        if message.stop_reason == "refusal":
            err = ToolCallMissingError(
                "Anthropic declined the structured request for "
                f"{req.tool_name!r}; stop_reason='refusal' category={message.refusal_category!r}"
            )
            err.usage = billed
            raise err
        raw_text = message.text
        if message.stop_reason != "end_turn" or not raw_text:
            err = ToolCallMissingError(
                "Anthropic Messages API did not return completed structured output "
                f"for {req.tool_name!r}; stop_reason={message.stop_reason!r}"
            )
            err.usage = billed
            raise err
        try:
            tool_input = json.loads(_strip_json_fence(raw_text) if output_mode == SCHEMA_GUIDED_JSON else raw_text)
        except json.JSONDecodeError as e:
            err = ToolCallMissingError(
                f"Anthropic structured output was not valid JSON for {req.tool_name!r}"
            )
            err.usage = billed
            raise err from e
        if not isinstance(tool_input, dict):
            err = ToolCallMissingError(
                f"Anthropic structured output was not an object for {req.tool_name!r}"
            )
            err.usage = billed
            raise err
        if output_mode == SCHEMA_GUIDED_JSON:
            # No grammar enforced the contract on the wire: the server grades the
            # answer against the ORIGINAL contract here, before any decode or
            # pipeline step sees it. A broken rule is a technical stop with its
            # bill (the owner's three-call contract buys no retry), never an
            # accepted answer.
            violations = contract_violations(tool_input, req.tool_schema)
            if violations:
                restored = _restore_strict_optional_omissions(tool_input, req.tool_schema)
                violations = contract_violations(restored, req.tool_schema)
                tool_input = restored if not violations else tool_input
            if violations:
                logger.error(
                    "anthropic_schema_guided_contract_violated stage=%s violations=%d first=%s",
                    req.generation_stage, len(violations), violations[0][:200],
                )
                err = ToolCallMissingError(
                    f"Anthropic answer for {req.tool_name!r} breaks the stage contract: "
                    + "; ".join(violations[:3])[:400],
                    code="LLM_CONTRACT_VIOLATION",
                )
                err.usage = billed
                err.response_artifact = {"contract_violations": violations}
                raise err
            observation.data["contract_grade"] = "conforming"
        try:
            # The wire says "omitted" with an explicit null where the original
            # property is optional (see _to_anthropic_strict_schema). The OpenAI
            # adapter's own decode puts only those omissions back, before the
            # server grades the original contract.
            tool_input = _restore_strict_optional_omissions(tool_input, req.tool_schema)
            if compact_verdicts:
                tool_input = decode_response(tool_input)
        except InvalidVerdictWire as exc:
            err = ToolCallMissingError("The verifier response used invalid wire metadata keys")
            err.usage = billed
            err.response_artifact = tool_input
            raise err from exc
        except Exception as exc:
            err = LLMPostprocessingError(
                "The completed model response needs local technical recovery."
            )
            err.usage = billed
            err.response_artifact = tool_input
            raise err from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        if total_input > reserved_input:
            logger.warning(
                "input_reservation_exceeded stage=%s reserved=%d billed=%d",
                getattr(req, "generation_stage", None),
                reserved_input,
                total_input,
            )
        logger.info(
            "anthropic_messages_call model=%s in=%d cached=%d written=%d out=%d thinking=%d "
            "latency_ms=%d cost_usd=%.4f stop=%s",
            model,
            total_input,
            cached,
            written,
            message.output_tokens,
            message.thinking_tokens,
            latency_ms,
            billed["estimated_cost_usd"],
            message.stop_reason,
        )
        return LLMResponse(
            reasoning_tokens=message.thinking_tokens,
            tool_input=tool_input,
            raw_text=raw_text,
            input_tokens=total_input,
            output_tokens=message.output_tokens,
            cache_read_tokens=cached,
            cache_creation_tokens=written,
            latency_ms=latency_ms,
            model=message.model or model,
            estimated_cost_usd=billed["estimated_cost_usd"],
            truncated=False,
            stop_reason=str(message.stop_reason),
            provider=PROVIDER_NAME,
        )

    async def _stream_message(
        self,
        sdk_kwargs: dict[str, Any],
        observation: ProviderObservation,
        *,
        model: str,
        stage: str,
        started: float,
        settled_streams: list[Any] | None = None,
    ) -> _Message:
        """Consume one streamed Messages call (raw SSE events) and return it accumulated.

        `messages.create(..., stream=True)` (anthropic 0.117.0) yields
        message_start (model, id, input usage), content_block_start/_delta/_stop
        (text_delta for the answer, thinking_delta for reasoning),
        message_delta (stop_reason, stop_details, cumulative usage) and
        message_stop. An `error` event is raised by the SDK itself as its typed
        status error. Close ownership and the degeneration watchdog are the
        OpenAI adapter's (A08-1, HX B-02): a settled stream is closed by the
        caller outside the deadline; every other ending closes here.
        """
        real_api_gate.check(PROVIDER_NAME, str(sdk_kwargs.get("model") or ""))
        stream = await self._client.messages.create(**sdk_kwargs, stream=True)
        observation.stream_opened(_stream_request_id(stream))
        message = _Message(model=model)
        run = 0
        longest = 0
        chars = 0
        try:
            async for event in stream:
                kind = getattr(event, "type", None)
                if kind == "message_start":
                    started_message = getattr(event, "message", None)
                    message.model = str(getattr(started_message, "model", "") or model)
                    message.id = getattr(started_message, "id", None)
                    message.absorb_usage(getattr(started_message, "usage", None))
                    # The silent phase is observed (2026-10-17: four author calls
                    # showed nothing for 189-248 s; whether the model was
                    # reasoning or the server stalled could not be read back).
                    observation.data["stream_message_start_ms"] = round((time.monotonic() - started) * 1000, 1)
                elif kind == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    if getattr(delta, "type", None) == "thinking_delta":
                        observation.data["stream_thinking_deltas"] = int(observation.data.get("stream_thinking_deltas") or 0) + 1
                        observation.data.setdefault("stream_first_thinking_ms", round((time.monotonic() - started) * 1000, 1))
                        continue
                    if getattr(delta, "type", None) != "text_delta":
                        continue
                    text = str(getattr(delta, "text", "") or "")
                    message.text_parts.append(text)
                    chars += len(text)
                    for character in text:
                        if character in _JSON_WHITESPACE:
                            run += 1
                            longest = max(longest, run)
                        else:
                            run = 0
                    observation.stream_delta(len(text), longest)
                    if longest >= _DEGENERATE_WHITESPACE_RUN:
                        observation.stream_ended("degenerate_abort")
                        raise self._degenerate(
                            message.text, model=model, stage=stage, started=started, whitespace_run=longest
                        )
                elif kind == "message_delta":
                    delta = getattr(event, "delta", None)
                    reason = getattr(delta, "stop_reason", None)
                    if reason:
                        message.stop_reason = str(reason)
                    details = getattr(delta, "stop_details", None)
                    category = getattr(details, "category", None)
                    if category:
                        message.refusal_category = str(category)
                    message.absorb_usage(getattr(event, "usage", None))
                elif kind == "message_stop":
                    message.completed = True
                    observation.stream_ended(
                        "completed"
                        if message.stop_reason == "end_turn"
                        else "failed"
                        if message.stop_reason == "refusal"
                        else "incomplete"
                    )
                    break
        finally:
            if message.completed and settled_streams is not None:
                settled_streams.append(stream)
            else:
                await _close_stream(stream)
        if not message.completed:
            raise _anthropic.APIConnectionError(
                message="The provider stream ended without a message_stop event.",
                request=_stream_http_request(stream),
            )
        message._request_id = _stream_request_id(stream)
        return message

    def _degenerate(
        self, partial_text: str, *, model: str, stage: str, started: float, whitespace_run: int
    ) -> DegenerateOutputError:
        elapsed_s = time.monotonic() - started
        logger.warning(
            "llm_degenerate_output_aborted model=%s stage=%s whitespace_run=%d "
            "output_chars=%d elapsed_s=%.1f",
            model,
            stage,
            whitespace_run,
            len(partial_text),
            elapsed_s,
        )
        err = DegenerateOutputError(
            f"The provider's structured answer degenerated into a run of {whitespace_run} "
            f"consecutive whitespace characters after {len(partial_text)} characters; "
            "the stream was aborted before it could consume the generation budget.",
            stage=stage,
            elapsed_s=round(elapsed_s, 1),
            whitespace_run=whitespace_run,
            output_chars=len(partial_text),
        )
        err.usage = {"latency_ms": int(elapsed_s * 1000), "model": model, "provider": PROVIDER_NAME}
        err.response_artifact = {
            "degenerate": True,
            "whitespace_run": whitespace_run,
            "partial_output_text": partial_text,
        }
        return err


# TWO OUTPUT MODES, ONE GRADE (owner root-cause plan R1a, 2026-10-16).
#
# Claude's constrained decoding compiles the schema to a grammar, and the
# compiler refuses the owner's ASSESS (108 grammar properties) and AUTHOR (129)
# contracts: vendor 400 "The compiled grammar is too large"
# (req_011Cg64R3FKfbe1PBRRKidBy, req_011Cg64R5bhYrWJHSsAQBSC3, claude-opus-5-5),
# and half of either contract is refused too (50 properties: 400), so no wire
# optimisation reaches the ceiling. Until this mode the adapter failed those
# stages closed, the factory declared the vendor ineligible, and every staging
# generation under PLAN_LLM_PROVIDER=anthropic ran on OpenAI.
#
# A contract the grammar cannot take is now sent SCHEMA-GUIDED: the contract
# itself is a static system block (cached with the stage prompt), the request
# carries no output_config.format, and the answer is graded against the
# ORIGINAL contract with jsonschema before anything reaches the pipeline. An
# answer that breaks the contract is a typed technical stop
# (LLM_CONTRACT_VIOLATION) with its bill, never an accepted answer and never a
# retry: the same fail-closed rule the strict grammar enforced on the wire.
# A contract the grammar accepts (VERIFY, 14 properties) keeps the grammar.
# (STRICT_GRAMMAR / SCHEMA_GUIDED_JSON are declared beside the model ids above.)

_SCHEMA_GUIDANCE = (
    "OUTPUT CONTRACT. Answer with exactly one JSON object and nothing else: no prose "
    "before or after it, no code fence. The object must conform to the JSON Schema below; "
    "the server validates every rule of it and rejects an answer that breaks one, so an "
    "optional property is either present with a valid value or omitted, every required "
    "property is present, no property outside the schema is added, and every enum value "
    "is copied exactly.\n"
)


def output_mode_for(problems: list[str]) -> str:
    return SCHEMA_GUIDED_JSON if problems else STRICT_GRAMMAR


def _schema_guidance_block(schema: dict[str, Any]) -> dict[str, Any]:
    """The contract as a static system block: one per stage, byte-identical across jobs, cached."""
    return {
        "type": "text",
        "text": _SCHEMA_GUIDANCE + json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        "static": True,
    }


def _with_schema_guidance(blocks: list[dict[str, Any]], schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Insert the guidance after the leading static run (before the per-case pool),
    so the cache breakpoint _system_blocks places still closes a static prefix."""
    out = [block for block in blocks or [] if isinstance(block, dict)]
    index = len(out)
    for position, block in enumerate(out):
        if block.get("static", True) is False:
            index = position
            break
    return out[:index] + [_schema_guidance_block(schema)] + out[index:]


def _strip_json_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped[3:]
        if stripped.lower().startswith("json"):
            stripped = stripped[4:]
        if stripped.endswith("```"):
            stripped = stripped[:-3]
    return stripped.strip()


def _closed(node: Any) -> Any:
    """The contract with every object closed (additionalProperties false unless the
    contract says otherwise): the strict wires of both vendors admit no property
    outside the schema, and the schema-guided grade admits none either."""
    if isinstance(node, dict):
        out = {key: _closed(value) for key, value in node.items()}
        if isinstance(out.get("properties"), dict) and "additionalProperties" not in out:
            out["additionalProperties"] = False
        return out
    if isinstance(node, list):
        return [_closed(item) for item in node]
    return node


def contract_violations(answer: Any, schema: dict[str, Any], *, limit: int = 12) -> list[str]:
    """Every rule of the ORIGINAL contract (objects closed) the answer breaks, as the server grades it."""
    validator = _jsonschema.Draft202012Validator(_closed(schema))
    found = []
    for error in sorted(validator.iter_errors(answer), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in error.absolute_path) or "<root>"
        found.append(f"{path}: {error.message}"[:200])
        if len(found) >= limit:
            break
    return found


def _system_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The request's system blocks, in order, with ONE cache breakpoint.

    The breakpoint closes the leading run of static blocks (a block flagged
    `static: False`, the per-case pool, ends it). Anthropic renders tools ->
    system -> messages and caches the exact prefix up to the breakpoint; the
    structured-output schema is injected into that prompt, and a stage sends one
    schema whatever the job (S8), so system + schema repeat byte-for-byte and the
    case in the user turn follows the cached prefix.
    """
    out: list[dict[str, Any]] = []
    last_static = -1
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text:
            continue
        static = block.get("static", True) is not False
        if static and last_static == len(out) - 1:
            last_static = len(out)
        out.append({"type": "text", "text": text})
    if last_static >= 0:
        out[last_static]["cache_control"] = {"type": "ephemeral"}
    return out


def _stream_http_request(stream: Any) -> Any:
    import httpx

    request = getattr(getattr(stream, "response", None), "request", None)
    if isinstance(request, httpx.Request):
        return request
    return httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _stream_request_id(stream: Any) -> str | None:
    """`request-id` of the streamed HTTP response (anthropic's request id header)."""
    try:
        headers = getattr(getattr(stream, "response", None), "headers", None)
        value = headers.get("request-id") if headers is not None else None
    except Exception:  # noqa: BLE001 - optional telemetry
        return None
    return value if isinstance(value, str) and value else None


def _estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int,
    *,
    cache_write_tokens: int = 0,
) -> float:
    """USD for one call. `input_tokens` is the whole prompt (cache reads and
    writes included), the convention the adapter normalises usage to."""
    rates = rates_or_default(
        PROVIDER_NAME, model, _ANTHROPIC_PRICING.get(model), _DEFAULT_ANTHROPIC_PRICING
    )
    return _shared_estimate_cost(
        rates,
        convention=INPUT_INCLUDES_CACHED_AND_WRITES,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
        vendor=PROVIDER_NAME,
        model=model,
    )
