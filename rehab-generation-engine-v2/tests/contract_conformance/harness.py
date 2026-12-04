"""Wire-valid adversarial answers for each of the three calls, fed through the server.

THE INVARIANT (root of roots, 2026-10-12). For ASSESS, AUTHOR and VERIFY, every
answer the wire schema ADMITS is ACCEPTED by the server's real grading and
delivery path: never a whole-run technical stop, and either a complete plan or
the designed per-item degradation (withheld / disclosed), never a silently
incomplete one. Three staging defects in a row were a server acceptance rule
with no wire counterpart (VERIFY verdict<->state coupling; SUPPORTED needs a
source; AUTHOR presentation-text coverage). The fixture provider answers each
stage IDEALLY, so no offline test ever produced the wire-valid answer the
server then refused.

HOW. No provider call. The real `CandidatePipeline` runs with the local fixture
provider; for the stage under test the fixture's ideal answer is turned into the
STRICT wire instance the provider would return (the request's own `tool_schema`
after every server transform, COMPILED by the vendor's own schema compiler:
`_to_openai_strict_schema` for openai, `_to_anthropic_strict_schema` for
anthropic, its `$defs` references inlined, which admits the same set), mutated
toward the minimum the strict schema still admits, validated by jsonschema
against that strict schema, restored by the adapter's own
`_restore_strict_optional_omissions`, and handed back to the server. The
verdict-name compaction (verdict_wire) is a key bijection with every constraint
kept, so the admitted set is the same in the long names used here.

Mutations, one per schema path (applied to every instance at that path):
  null    - a property the strict wire admits as null (optional or nullable);
  omit    - a property the strict wire leaves optional, left out;
  empty   - an array cut to its minItems (absent = 0);
  enum    - every other value of an enum leaf; booleans flipped;
  bound   - an integer at its declared minimum / maximum;
  combo   - for an array row: the product of its enum leaves x each of its
            array leaves empty or kept (VERIFY: verdict x requirement_state x
            source presence), capped.
plus `all_minimal`: every null/empty mutation at once.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from jsonschema import Draft202012Validator

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.fixture_provider import (
    FixtureEvidenceRetriever, FixtureLLMProvider,
)
from app.features.plan_generation.infrastructure.anthropic_provider import _to_anthropic_strict_schema
from app.features.plan_generation.infrastructure.openai_provider import (
    _restore_strict_optional_omissions, _to_openai_strict_schema,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool

STAGES = ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")
# The staging failure (job 78dc2e0b) was a Russian request on an English master.
CASE = "Взрослый после операции на правом колене. Ходит с ходунками, клинически стабилен."
LANGUAGE = "ru"
COMBO_CAP = 256
# The policy staging runs (signed 2026-10-11.staging.1, dispatch to openai only: typed-v1 evidence needs,
# required-only retrieval, clinician-draft review) and the bench's legacy one.
STAGING_POLICY = "policy_bundles/uzcure-rehab-policy-2026-10-11.staging.candidate.json"
POLICIES = ("staging", "bench")
# The vendors whose schema compiler the sweep proves (the wire each one sends).
VENDORS = ("openai", "anthropic")


def _inline(schema: Any, defs: dict | None = None) -> Any:
    """`schema` with every `#/$defs/<name>` reference replaced by its fragment: the same set."""
    if defs is None:
        defs = (schema.get("$defs") or {}) if isinstance(schema, dict) else {}
    if isinstance(schema, list):
        return [_inline(item, defs) for item in schema]
    if not isinstance(schema, dict):
        return schema
    node = schema
    while "$ref" in node:
        node = {**defs[node["$ref"].split("/")[-1]], **{k: v for k, v in node.items() if k != "$ref"}}
    return {k: _inline(v, defs) for k, v in node.items() if k != "$defs"}


def compiled_wire(schema: dict, vendor: str) -> dict:
    """The strict schema `vendor`'s adapter sends for `schema` (references inlined)."""
    if vendor == "anthropic":
        return _inline(_to_anthropic_strict_schema(schema).schema)
    if vendor == "openai":
        return _to_openai_strict_schema(schema)
    raise ValueError(vendor)


def staging_provider() -> str:
    (row,) = policy_payload("staging")["provider_privacy_policies"]
    return row["provider"]


def policy_payload(name: str) -> dict:
    if name == "bench":
        return BENCH_POLICY_PAYLOAD
    from pathlib import Path as _Path
    return json.loads((_Path(__file__).resolve().parents[2] / STAGING_POLICY).read_text(encoding="utf-8"))

Path = tuple  # of str keys and "*" for any list index


# ── the strict wire instance ────────────────────────────────────────────────


def _branches(node: dict) -> list[dict]:
    return [b for b in node.get("anyOf") or [] if isinstance(b, dict)]


def _admits_null(node: dict) -> bool:
    kind = node.get("type")
    return (kind == "null" or isinstance(kind, list) and "null" in kind
            or None in (node.get("enum") or [])
            or any(_admits_null(b) for b in _branches(node)))


def _enum_values(node: Any) -> list:
    if not isinstance(node, dict):
        return []
    found = [v for v in node.get("enum") or [] if v is not None]
    for branch in _branches(node):
        found += [v for v in _enum_values(branch) if v not in found]
    return found


def _is_array(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    kind = node.get("type")
    return kind == "array" or isinstance(kind, list) and "array" in kind or any(_is_array(b) for b in _branches(node))


def to_strict_instance(value: Any, schema: Any) -> Any:
    """`value` (an answer in the original contract) as the strict wire carries it:
    every property the strict schema requires present, an omitted one as null; an
    omitted property the strict schema leaves optional stays omitted."""
    if not isinstance(schema, dict):
        return value
    branches = _branches(schema)
    if branches:
        for branch in branches:
            candidate = to_strict_instance(value, branch)
            if Draft202012Validator(branch).is_valid(candidate):
                return candidate
        return value
    if isinstance(value, dict) and "properties" in schema:
        out = {}
        required = set(schema.get("required") or [])
        for key, child in schema["properties"].items():
            if key in value:
                out[key] = to_strict_instance(value[key], child)
            elif key in required:
                out[key] = None
        return out
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [to_strict_instance(item, schema["items"]) for item in value]
    return value


def _branch_for(value: Any, node: dict) -> dict:
    """The non-null alternative of `node` that `value` takes."""
    branches = _branches(node)
    if not branches:
        return node
    for branch in branches:
        if branch.get("type") != "null" and Draft202012Validator(branch).is_valid(value):
            return branch
    return next((b for b in branches if b.get("type") != "null"), node)


# ── mutation candidates, from the instance and its strict schema together ──


@dataclass(frozen=True)
class Mutation:
    op: str
    path: Path
    value: Any = None
    combo: tuple = ()
    # "all": every row at a "*"; "first": only the first row of the outermost
    # list - one item among several, which the server must handle per item.
    scope: str = "all"

    @property
    def label(self) -> str:
        where = ".".join(self.path) or "<root>"
        if self.scope == "first":
            where = where.replace("*", "0", 1)
        if self.op == "combo":
            return f"combo {where} " + json.dumps(dict(self.combo), sort_keys=True, ensure_ascii=False)
        if self.op in ("enum", "bound"):
            return f"{self.op} {where}={json.dumps(self.value, ensure_ascii=False)}"
        if self.op == "omit":
            return f"omit {where}.{self.value}" if self.path else f"omit {self.value}"
        return f"{self.op} {where}"


def candidates(instance: Any, strict: dict) -> list[Mutation]:
    found: dict[str, Mutation] = {}

    def add(mutation: Mutation) -> None:
        found.setdefault(mutation.label, mutation)
        if "*" in mutation.path:
            first = Mutation(mutation.op, mutation.path, mutation.value, mutation.combo, "first")
            found.setdefault(first.label, first)

    def walk(value: Any, node: Any, path: Path) -> None:
        if not isinstance(node, dict):
            return
        if value is not None and _admits_null(node) and path:
            add(Mutation("null", path))
        if value is None:
            return
        original = node
        node = _branch_for(value, node)
        if isinstance(value, dict):
            props = node.get("properties") or {}
            required = set(node.get("required") or [])
            for key, child in value.items():
                if key in props:
                    if key not in required:
                        add(Mutation("omit", path, key))
                    walk(child, props[key], (*path, key))
            _row_combos(value, original, path)
        elif isinstance(value, list):
            if len(value) > int(node.get("minItems") or 0):
                add(Mutation("empty", path))
            for item in value:
                walk(item, node.get("items") or {}, (*path, "*"))
        elif isinstance(value, bool):
            add(Mutation("enum", path, not value))
        elif isinstance(value, str) and _enum_values(original):
            # Every alternative's values: a value of another branch is admitted
            # when the row takes that branch (decided by validation).
            for option in _enum_values(original):
                if option != value:
                    add(Mutation("enum", path, option))
        elif isinstance(value, int) and node.get("type") in ("integer", ["integer", "null"]):
            for key in ("minimum", "maximum"):
                if isinstance(node.get(key), int) and node[key] != value:
                    add(Mutation("bound", path, node[key]))

    def _row_combos(value: dict, node: dict, path: Path) -> None:
        """The product over EVERY branch of the row schema (VERIFY's coupling is
        anyOf branches), so combinations of different branches are generated and
        the strict validator, not the generator, decides admission."""
        if not path or path[-1] != "*":
            return
        values: dict[str, list] = {}
        for branch in _branches(node) or [node]:
            for key, child in (branch.get("properties") or {}).items():
                for option in _enum_values(child):
                    values.setdefault(key, [])
                    if option not in values[key]:
                        values[key].append(option)
                if _is_array(child) and isinstance(value.get(key), list) and value[key]:
                    values[key] = ["<kept>", "<empty>"]
        axes = [(key, options) for key, options in values.items() if len(options) > 1]
        if len(axes) < 2:
            return
        for combo in itertools.islice(itertools.product(*(values for _, values in axes)), COMBO_CAP):
            add(Mutation("combo", path, combo=tuple(zip((k for k, _ in axes), combo))))

    walk(instance, strict, ())
    return list(found.values())


def _apply_at(value: Any, path: Path, fn: Callable[[Any], Any]) -> Any:
    if not path:
        return fn(value)
    head, rest = path[0], path[1:]
    if head == "*":
        return [_apply_at(item, rest, fn) for item in value] if isinstance(value, list) else value
    if isinstance(value, dict) and head in value and value[head] is not None:
        return {**value, head: _apply_at(value[head], rest, fn)}
    return value


def _first_only(fn: Callable[[Any], Any], path: Path, instance: Any) -> Any:
    index = path.index("*")
    def head(value: Any) -> Any:
        if not isinstance(value, list) or not value:
            return value
        return [_apply_at(value[0], path[index + 1:], fn), *value[1:]]
    return _apply_at(instance, path[:index], head)


def apply(mutation: Mutation, instance: Any) -> Any:
    if mutation.scope == "first":
        return _first_only(lambda v: apply(Mutation(mutation.op, (), mutation.value, mutation.combo), v),
                           mutation.path, instance)
    if mutation.op == "null":
        return _apply_at(instance, mutation.path, lambda _: None)
    if mutation.op == "omit":
        return _apply_at(instance, mutation.path,
                         lambda v: {k: x for k, x in v.items() if k != mutation.value} if isinstance(v, dict) else v)
    if mutation.op == "empty":
        return _apply_at(instance, mutation.path, lambda v: [])
    if mutation.op in ("enum", "bound"):
        return _apply_at(instance, mutation.path, lambda _: mutation.value)
    if mutation.op == "combo":
        def row(item: Any) -> Any:
            if not isinstance(item, dict):
                return item
            item = dict(item)
            for key, choice in mutation.combo:
                if choice == "<empty>":
                    item[key] = []
                elif choice != "<kept>":
                    item[key] = choice
            return item
        return _apply_at(instance, mutation.path, row)
    raise ValueError(mutation.op)


def all_minimal(instance: Any, strict: dict, skip: Callable[[str], bool] = lambda label: False) -> Any:
    """Every null/empty mutation at once, except those `skip` names (a known open gap,
    so the combined answer still tests every other rule)."""
    value = instance
    for mutation in candidates(instance, strict):
        if mutation.op in ("null", "empty", "omit") and not skip(mutation.label):
            changed = apply(mutation, value)
            if Draft202012Validator(strict).is_valid(changed):
                value = changed
    return value


# ── running the server with one stage's answer replaced ─────────────────────


@dataclass
class Result:
    stage: str
    label: str
    wire_valid: bool
    disposition: str | None = None
    failure: str | None = None
    error: str | None = None
    coverage: dict | None = None
    states: dict | None = None
    findings: list = field(default_factory=list)

    @property
    def technical_stop(self) -> bool:
        return self.error is not None or self.disposition == "TECHNICAL_FAILURE"

    @property
    def silently_incomplete(self) -> bool:
        """Delivered, yet a presented language the AUTHOR answer was to supply is not
        there - the staging 78dc2e0b shape (author coverage incomplete)."""
        return self.coverage is not None and self.coverage.get("complete") is False

    @property
    def locales_incomplete(self) -> bool:
        return bool(self.states) and any(state != "READY" for state in self.states.values())

    @property
    def author_abstained(self) -> bool:
        """The author declined to write a plan (an abstaining verdict): the designed
        clinical end of that answer (HOLD, or for want of evidence over an empty
        pack the evidence stop, OM-54), whatever the run's disposition."""
        return any(str(f.get("detail") or "").startswith("layer 2 abstained") for f in self.findings)

    @property
    def gap(self) -> bool:
        # One delivery path (R-W7-1): what the verifier refused is withheld on the plan
        # itself, so a wire-valid answer that ends in a technical stop is a gap (the d18
        # "designed remainder" exemption is retired with the remainder).
        return self.wire_valid and ((self.technical_stop and not self.author_abstained)
                                    or self.silently_incomplete)


class MutatingProvider:
    """The fixture provider, with `stage`'s answer replaced by `transform(strict, answer)`."""

    def __init__(self, stage: str, transform: Callable[[dict, dict], dict] | None, inner: Any,
                 vendor: str = "openai") -> None:
        self.inner = inner
        self.stage = stage
        self.transform = transform
        self.vendor = vendor
        self.seen: list[dict] = []

    @property
    def calls(self):
        return self.inner.calls

    async def call_with_tool(self, req):
        response = await self.inner.call_with_tool(req)
        if req.generation_stage != self.stage or self.transform is None:
            return response
        strict = compiled_wire(req.tool_schema, self.vendor)
        wire = to_strict_instance(response.tool_input, strict)
        answer = self.transform(strict, wire)
        self.seen.append({"strict": strict, "wire": wire, "answer": answer,
                          "valid": Draft202012Validator(strict).is_valid(answer)})
        restored = _restore_strict_optional_omissions(answer, req.tool_schema)
        from dataclasses import replace
        return replace(response, tool_input=restored, raw_text=json.dumps(restored, ensure_ascii=False))

    async def preflight(self):
        return await self.inner.preflight()

    def get_status_map(self):
        return self.inner.get_status_map()


def _base(policy: str) -> tuple[Any, Any, str, list[str]]:
    """The ideal double, its evidence, the case and its source ids, per policy.

    The local fixture provider cannot answer the staging policy's typed-v1
    ASSESS (measured: ToolCallMissingError at call 1), so the staging policy runs
    on the bench's schema-driven double with its referential hooks, as
    tests/unit/test_minimum_staging_policy.py does; the bench policy on the
    local fixture provider (the LLM_FIXTURE_MODE stack)."""
    if policy == "staging":
        from tests.bench import candidate_hooks
        from tests.bench.fixtures import BenchEvidence
        from tests.bench.schema_double import SchemaDrivenProvider

        def assess(req, value):
            value = candidate_hooks.assess(req, value)
            for query in value.get("evidence_queries") or []:
                query.update(status="REQUIRED", need_state="SUPPORTED")
            return value

        def author(req, value):
            # The bench author cites a placeholder PMID ("90000000") when nothing was
            # retrieved (required-only retrieval of a SUPPORTED need retrieves none):
            # an invented citation inside the IDEAL answer. An ideal answer cites
            # what it was given, so those statements cite the supplied patient fact.
            value = candidate_hooks.author(req, value)
            facts = candidate_hooks._supplied_ids(req)
            for row in value.get("statements") or []:
                if (row.get("provenance") or {}).get("pmid") == "90000000" and facts:
                    row["provenance"] = {"channel": "PATIENT_FACT", "patient_fact_id": facts[0]}
            return value

        return (SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess,
                                            "author_grounded_rehabilitation_plan": author}),
                BenchEvidence(), STAGING_CASE, ["src-1", "src-2"])
    return FixtureLLMProvider(), FixtureEvidenceRetriever(), CASE, ["case_history"]


STAGING_CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. No wound complication."
)


def run(stage: str, transform: Callable[[dict, dict], dict] | None, policy: str = "staging",
        vendor: str = "openai"):
    from tests.bench import candidate_hooks

    inner, evidence, case, sources = _base(policy)
    provider = MutatingProvider(stage, transform, inner, vendor)

    async def no_sleep(_):
        pass

    previous = candidate_hooks.AUTHORED_STATEMENT_COUNT
    # Several claims, so one refused item among several is distinguishable
    # from a refused plan.
    candidate_hooks.AUTHORED_STATEMENT_COUNT = 3
    try:
        return _run(provider, evidence, case, sources, policy, no_sleep), provider
    finally:
        candidate_hooks.AUTHORED_STATEMENT_COUNT = previous


def _run(provider, evidence, case, sources, policy, no_sleep):
    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(policy_payload(policy)),
        # The vendor the signed staging policy permits (2026-10-11.staging.1: openai only),
        # read from the bundle so the harness can never grade a vendor staging does not use.
        provider_name=staging_provider() if policy == "staging" else "bench",
    )
    return asyncio.run(pipeline.run(
        case_text=case, target_language=LANGUAGE, source_ids=sources,
        presentation_contract_version=p.MASTER_CONTRACT,
    ))


def probe(stage: str, policy: str = "staging", vendor: str = "openai") -> tuple[dict, dict]:
    """The strict schema and strict wire instance of `stage`'s ideal fixture answer."""
    _, provider = run(stage, lambda strict, wire: wire, policy, vendor)
    assert provider.seen, f"stage {stage} was never called"
    return provider.seen[0]["strict"], provider.seen[0]["wire"]


def judge(stage: str, label: str, transform, policy: str = "staging", vendor: str = "openai") -> Result:
    try:
        outcome, provider = run(stage, transform, policy, vendor)
    except Exception as exc:  # a crash is a technical stop too
        return Result(stage, label, wire_valid=True, error=f"{type(exc).__name__}: {exc}"[:300])
    valid = all(row["valid"] for row in provider.seen) if provider.seen else False
    views = (outcome.artifact or {}).get("plan_presentations") or {}
    return Result(
        stage, label, wire_valid=valid, disposition=outcome.disposition, failure=outcome.failure,
        coverage=views.get("author_coverage"),
        states={lang: row.get("state") for lang, row in (views.get("presentations") or {}).items()},
        findings=[{k: str(f.get(k))[:300] for k in ("kind", "code", "detail") if f.get(k)} for f in outcome.findings[-2:]],
    )


def sweep(stage: str, policy: str = "staging", vendor: str = "openai",
          skip: Callable[[str], bool] = lambda label: False) -> Iterator[Result]:
    strict, wire = probe(stage, policy, vendor)
    validator = Draft202012Validator(strict)
    yield judge(stage, "ideal", lambda s, w: w, policy, vendor)
    seen = {json.dumps(wire, sort_keys=True, ensure_ascii=False)}
    for mutation in candidates(wire, strict):
        # Decided on the probe's instance; the run re-applies it to its own answer.
        mutated = apply(mutation, wire)
        if not validator.is_valid(mutated):
            continue
        # The same answer reached by two mutations (a one-row list's "first" and
        # "all") is judged once.
        key = json.dumps(mutated, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        yield judge(stage, mutation.label, lambda s, w, m=mutation: apply(m, w), policy, vendor)
    yield judge(stage, "all_minimal", lambda s, w: all_minimal(w, s, skip), policy, vendor)
