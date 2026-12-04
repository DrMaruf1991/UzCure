"""A provider double that answers ANY generation stage, and counts what it was asked.

WHY THIS EXISTS. The directive is: reproduce and measure first, change the
architecture second, and never use a paid generation as the debug loop. To
measure the incumbent pipeline we must be able to RUN it — all of it, every
stage, to completion — with no provider and no money. The obstacle is that each
stage sends a different tool schema, so a hand-written fake can only answer the
stages someone remembered to write.

`SchemaDrivenProvider` removes that limit. Every `LLMRequest` carries the exact
`tool_schema` the provider must satisfy, so the double SYNTHESISES a minimal
valid instance of that schema instead of holding canned answers. A stage added
tomorrow is answered without touching this file, and the same double therefore
measures the incumbent and the candidate on identical terms — which is the only
way a BEFORE/AFTER table means anything.

What it records per call is the measurement: stage, tool, the system blocks
(hashed, so a prefix that changes between calls is visible without keeping PHI),
user-message size, the declared output ceiling, effort and deadline. From that
the bench computes physical call counts per stage and the cacheable shared
prefix — the two numbers the architecture argument turns on.

It is deliberately dumb about clinical meaning: it does not know what a good
plan looks like and must never be used to judge clinical quality. Referential
integrity that the pipeline enforces (registry ids that must exist, claim paths
that must be answered) is supplied by explicit hooks, so what the pipeline
requires stays visible here rather than being faked by accident.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from hypothesis import find, settings
from hypothesis.strategies import from_regex

from app.features.plan_generation.application.ports import LLMRequest, LLMResponse


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:12]


@dataclass
class RecordedCall:
    """One provider call, reduced to what a measurement needs and no PHI."""

    index: int
    stage: str
    tool_name: str
    system_block_shas: tuple[str, ...]
    system_chars: int
    user_chars: int
    max_output_tokens: int
    thinking_effort: str | None
    routing_tier: str | None
    deadline_s: float | None
    schema_sha: str

    @property
    def input_chars(self) -> int:
        return self.system_chars + self.user_chars

    def as_row(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "stage": self.stage,
            "tool": self.tool_name,
            "system_chars": self.system_chars,
            "user_chars": self.user_chars,
            "input_chars": self.input_chars,
            "max_output_tokens": self.max_output_tokens,
            "thinking_effort": self.thinking_effort,
            "routing_tier": self.routing_tier,
            "deadline_s": self.deadline_s,
            "schema_sha": self.schema_sha,
            "system_block_shas": list(self.system_block_shas),
        }


class SchemaSynthesisError(RuntimeError):
    """The schema asked for something this synthesiser cannot build."""


def _resolve(schema: dict[str, Any], root: dict[str, Any], path: str) -> dict[str, Any]:
    """Follow a local `$ref` to its definition.

    Pydantic emits every enum and nested model as a `$ref` into `$defs`, so a
    synthesiser that does not follow references answers a Literal field with a
    free-text string and the stage rejects it. Only in-document references are
    followed; anything remote is a schema this bench has no business inventing.
    """
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema:
        seen += 1
        if seen > 20:
            raise SchemaSynthesisError(f"{path}: reference cycle")
        reference = str(schema["$ref"])
        if not reference.startswith("#/"):
            raise SchemaSynthesisError(f"{path}: non-local reference {reference}")
        target: Any = root
        for segment in reference[2:].split("/"):
            segment = segment.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, dict) or segment not in target:
                raise SchemaSynthesisError(f"{path}: cannot resolve {reference}")
            target = target[segment]
        rest = {key: value for key, value in schema.items() if key != "$ref"}
        schema = {**target, **rest} if rest else target
    return schema


def synthesise(
    schema: dict[str, Any],
    *,
    path: str = "root",
    depth: int = 0,
    root: dict[str, Any] | None = None,
    word: str = "alpha",
) -> Any:
    """The smallest value that satisfies `schema`.

    Enum first, because an enum is the schema stating the only acceptable
    answers; then type. Arrays honour `minItems`, so a schema demanding at least
    one phase gets one. Depth is bounded so a recursive schema cannot hang.
    """
    if depth > 14:
        raise SchemaSynthesisError(f"{path}: schema deeper than 14 levels")
    if not isinstance(schema, dict):
        raise SchemaSynthesisError(f"{path}: not a schema object")
    if root is None:
        root = schema
    schema = _resolve(schema, root, path)

    for combinator in ("allOf", "anyOf", "oneOf"):
        if combinator in schema:
            options = schema[combinator]
            if combinator == "allOf":
                merged: dict[str, Any] = {}
                for part in options:
                    if isinstance(part, dict):
                        merged.update(_resolve(part, root, path))
                return synthesise(merged, path=path, depth=depth + 1, root=root, word=word)
            for option in options:
                if not isinstance(option, dict):
                    continue
                resolved = _resolve(option, root, path)
                if resolved.get("type") != "null":
                    return synthesise(resolved, path=path, depth=depth + 1, root=root, word=word)
            return None

    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]

    declared = schema.get("type")
    if isinstance(declared, list):
        declared = next((t for t in declared if t != "null"), declared[0])

    if declared == "object" or (declared is None and "properties" in schema):
        properties: dict[str, Any] = schema.get("properties") or {}
        required = list(schema.get("required") or list(properties.keys()))
        out: dict[str, Any] = {}
        for name in required:
            sub = properties.get(name)
            out[name] = (
                ""
                if sub is None
                else synthesise(
                    sub, path=f"{path}.{name}", depth=depth + 1, root=root, word=word
                )
            )
        return out
    if declared == "array":
        items = schema.get("items") or {"type": "string"}
        count = max(int(schema.get("minItems") or 1), 1)
        return [
            synthesise(items, path=f"{path}[{i}]", depth=depth + 1, root=root, word=word)
            for i in range(count)
        ]
    if declared == "integer":
        return int(_numeric_floor(schema))
    if declared == "number":
        return float(_numeric_floor(schema))
    if declared == "boolean":
        return False
    if declared == "null":
        return None
    return _string_for(schema, path, word)


def _numeric_floor(schema: dict[str, Any]) -> float:
    """The smallest number the schema allows, taking zero seriously.

    A field declared `ge=0` means zero is legal and usually means "none of
    these", so answering 1 invents a comorbidity, a missing safety fact or a
    prior failure that the case never had. Returning the true floor is what lets
    a synthesised profile pass the cross-field rules the stage enforces.
    """
    if "minimum" in schema:
        return float(schema["minimum"])
    if "exclusiveMinimum" in schema:
        return float(schema["exclusiveMinimum"]) + 1
    return 0.0


_PATTERN_SAMPLES: dict[str, str] = {}


def _sample_for_pattern(pattern: str, word: str) -> str:
    """The smallest string matching `pattern`, found once and reused.

    `hypothesis.find` is seeded randomly unless derandomized: measured 2026-10-11
    over 40 seeds, a time pattern gave "20:00" 37 times and "20:01"/"20:02" 3 times,
    so two processes built different requests for one case (the byte-identity test
    flaked once in ~70 runs). Derandomized, it gives "20:00" every time. If the regex
    engine cannot produce one, a digit-bearing word is the honest fallback.
    """
    import re

    cached = _PATTERN_SAMPLES.get(pattern)
    if cached is not None:
        return cached
    sample: str | None = None
    try:
        sample = find(
            from_regex(pattern, fullmatch=True), lambda _: True,
            settings=settings(database=None, derandomize=True),
        )
    except Exception:  # noqa: BLE001 - a fixture, so any failure falls back
        sample = None
    if not sample or not re.search(pattern, sample):
        sample = f"{word} 1" if re.search(pattern, f"{word} 1") else "08:00"
    _PATTERN_SAMPLES[pattern] = sample
    return sample


def _string_for(schema: dict[str, Any], path: str, word: str = "alpha") -> str:
    """A short lowercase Latin word, padded only when the schema demands length.

    Field names were used here first, which produced values like
    `bench-medication_evidence_terms`. Several stages validate their own strings
    (a medication term must be a short Latin generic name, an id must match a
    pattern), so a decorated name is rejected and the bench measures a rejection
    rather than the stage. A neutral short word passes the generic constraints;
    anything with a real format still needs an explicit hook, which is the point.
    """
    # A `pattern` is the schema stating the exact shape, and a forced-tool
    # provider honours it. The double must too, or full-schema validation
    # (2026-09-05) refuses every synthesised plan at `dose_times`/`duration`.
    pattern = schema.get("pattern")
    if pattern:
        return _sample_for_pattern(str(pattern), word)

    declared_format = str(schema.get("format") or "")
    description = str(schema.get("description") or "")
    name = path.rsplit(".", 1)[-1].split("[")[0]
    # A hand-written JSON schema states its format in prose, because prose is
    # what the model reads. `start_date` is declared `{"type": "string",
    # "description": "ISO 8601 date YYYY-MM-DD"}`, so a synthesiser that reads
    # only `format` answers with a word and the plan is rejected. Reading the
    # description is reading the same instruction the model was given.
    if not declared_format and (
        "YYYY-MM-DD" in description
        or "ISO 8601 date" in description
        or name.endswith("_date")
    ):
        declared_format = "date"
    if declared_format in {"date", "date-time"}:
        from datetime import date, datetime, timezone

        return (
            date.today().isoformat()
            if declared_format == "date"
            else datetime.now(timezone.utc).isoformat()
        )
    if declared_format in {"uri", "url"}:
        return "https://example.invalid/bench"
    base = word
    minimum = int(schema.get("minLength") or 0)
    if minimum and len(base) < minimum:
        base = base + "x" * (minimum - len(base))
    maximum = int(schema.get("maxLength") or 0)
    if maximum and len(base) > maximum:
        base = base[:maximum]
    return base


StageHook = Callable[[LLMRequest, Any], Any]


@dataclass
class SchemaDrivenProvider:
    """Answers every stage from its own schema; records every call.

    `hooks` maps a generation stage (or a tool name) to a function taking the
    request and the synthesised value and returning what to send back. Hooks
    exist for referential integrity the pipeline enforces — a registry id that
    must exist, a verdict that must name the claim it judges — so every hook is
    itself evidence that the pipeline requires that thing.
    """

    hooks: dict[str, StageHook] = field(default_factory=dict)
    calls: list[RecordedCall] = field(default_factory=list)
    fail_on_unhooked: bool = False
    # The word every synthesised string is built from. A plan authored in
    # Russian or Uzbek Cyrillic is checked against its own script, so a Latin
    # placeholder is refused by the language gate and the bench would measure
    # that refusal instead of the pipeline. The caller sets the script; the
    # bench is not asserting anything about language quality by doing so.
    word: str = "alpha"

    def _record(self, req: LLMRequest) -> RecordedCall:
        system_text = json.dumps(req.system, ensure_ascii=False)
        shas = tuple(
            sha12(json.dumps(block, ensure_ascii=False, sort_keys=True))
            for block in (req.system or [])
        )
        call = RecordedCall(
            index=len(self.calls),
            stage=str(req.generation_stage or "unattributed"),
            tool_name=str(req.tool_name or ""),
            system_block_shas=shas,
            system_chars=len(system_text),
            user_chars=len(req.user_message or ""),
            max_output_tokens=int(req.max_output_tokens or 0),
            thinking_effort=req.thinking_effort,
            routing_tier=req.routing_tier,
            deadline_s=req.deadline_s,
            schema_sha=sha12(json.dumps(req.tool_schema, sort_keys=True)),
        )
        self.calls.append(call)
        return call

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        call = self._record(req)
        value = synthesise(req.tool_schema, word=self.word)
        hook = self.hooks.get(call.stage) or self.hooks.get(call.tool_name)
        if hook is not None:
            value = hook(req, value)
        elif self.fail_on_unhooked:
            raise SchemaSynthesisError(f"no hook for stage {call.stage}")
        if not isinstance(value, dict):
            value = {"value": value}
        if call.stage == "author_grounded_rehabilitation_plan":
            # THE PER-NEED CONTRACT AT THE BOUNDARY (candidate 33): every offered need
            # decided, every registry exercise bound to the need that offered it, after
            # the hook (tests replace the plan after candidate_hooks.author returns).
            from tests.bench.candidate_hooks import bind_offered_needs as _bind_needs

            value = _bind_needs(req, value)
        # THE REAL CONTRACT AT THE BOUNDARY: on the four-language AUTHOR wire each
        # presented plan text the hook wrote in English is sent as four texts.
        from app.features.plan_generation.infrastructure.fixture_provider import four_language_wire_answer
        from tests.bench.candidate_hooks import fixture_translation as _bench_translation
        from app.features.plan_generation.application.llm_functions import PRESENTATION_TEXT_KEYS as _KEYS

        value = four_language_wire_answer(
            value, req.tool_schema, lambda english, language: _bench_translation(english, _KEYS[language]))
        # Token counts here are the arithmetic of the bench at four characters
        # per token, never a report from a provider. Every table using them says so.
        approx_in = call.input_chars // 4
        approx_out = max(len(json.dumps(value, ensure_ascii=False)) // 4, 1)
        return LLMResponse(
            tool_input=value,
            raw_text=json.dumps(value, ensure_ascii=False),
            input_tokens=approx_in,
            output_tokens=approx_out,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=0,
            model="schema-double",
            estimated_cost_usd=0.0,
            provider="bench",
        )

    async def preflight(self) -> dict[str, Any]:
        return {
            "ok": True,
            "transient": False,
            "model": "schema-double",
            "error_type": None,
            "message": "bench",
            "latency_ms": 0,
        }

    def get_status_map(self) -> dict[str, Any]:
        return {}

    def per_stage(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for call in self.calls:
            row = out.setdefault(
                call.stage,
                {"calls": 0, "input_chars": 0, "output_ceiling": 0, "schemas": set()},
            )
            row["calls"] += 1
            row["input_chars"] += call.input_chars
            row["output_ceiling"] += call.max_output_tokens
            row["schemas"].add(call.schema_sha)
        for row in out.values():
            row["schemas"] = len(row["schemas"])
        return out

    def cacheable_prefix_blocks(self, stage: str | None = None) -> dict[str, Any]:
        """How many leading system blocks are byte-identical across calls.

        A provider prefix cache can only reuse a prefix that does not change, so
        the count of identical LEADING blocks across a stage is the ceiling on
        what that stage can ever cache. Measured, not argued from the prompt code.
        """
        selected = [c for c in self.calls if stage is None or c.stage == stage]
        if len(selected) < 2:
            return {"calls": len(selected), "shared_leading_blocks": None}
        first = selected[0].system_block_shas
        shared = 0
        for position in range(len(first)):
            block = first[position]
            if all(
                len(c.system_block_shas) > position and c.system_block_shas[position] == block
                for c in selected
            ):
                shared += 1
            else:
                break
        return {
            "calls": len(selected),
            "shared_leading_blocks": shared,
            "total_leading_blocks": len(first),
        }
