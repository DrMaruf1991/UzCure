"""The AUTHOR wire writes every presented plan text in four languages (owner, 2026-10-12).

STAGING (job 78dc2e0b, engine ed6c99a, a Russian request on the English master):
outcome draft_incomplete; author_coverage {"texts": 65, "missing": {"ru": 65,
"uz": 65, "uz-cyrl": 65}}. The AUTHOR answer listed 8 presentation_texts entries
for a master with 105 presented paths. Root L1 (513e06e) made the free list
REQUIRED, not COMPLETE: a list keyed by English cannot be forced by a strict
schema to hold one entry per text the same answer writes.

Invariants:
1. the presented leaves the wire wraps are exactly the leaves the server
   presents (plan_presentations.presentation_texts), for every plan shape the
   wire admits;
2. on the AUTHOR request the pipeline actually sends, an answer missing ANY
   language for ANY written text is not wire-valid (jsonschema, the server's
   own grade, over the strict form the provider decodes);
3. the split gives the English plan exactly (strings at every presented leaf)
   and one pair per leaf: author coverage complete by construction;
4. a registry-bound exercise text keeps the registry's reviewed locales: an
   author's own translation of it is never presented.
"""

from __future__ import annotations

import asyncio
import itertools
import re
from copy import deepcopy
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.llm_functions import answer_schema_violations
from app.features.plan_generation.infrastructure.fixture_provider import FixtureEvidenceRetriever, FixtureLLMProvider
from app.features.plan_generation.infrastructure.openai_provider import (
    _restore_strict_optional_omissions, _to_openai_strict_schema,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool

AUTHOR = "author_grounded_rehabilitation_plan"
CASE = "Взрослый после операции на правом колене. Ходит с ходунками, клинически стабилен."
TRANSLATION_KEYS = ("ru", "uz", "uz_cyrl")


class Capture:
    """The fixture provider, recording the AUTHOR request and answer it sent."""

    def __init__(self, transform=None):
        self.inner = FixtureLLMProvider()
        self.transform = transform
        self.request = None
        self.answer = None

    @property
    def calls(self):
        return self.inner.calls

    async def call_with_tool(self, req):
        response = await self.inner.call_with_tool(req)
        if req.generation_stage == AUTHOR:
            self.request = req
            if self.transform is not None:
                from dataclasses import replace
                response = replace(response, tool_input=self.transform(deepcopy(response.tool_input)))
            self.answer = deepcopy(response.tool_input)
        return response

    async def preflight(self):
        return await self.inner.preflight()

    def get_status_map(self):
        return self.inner.get_status_map()


def _run(transform=None, requested="ru"):
    provider = Capture(transform)

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=CASE, target_language=requested, source_ids=["case_history"],
        presentation_contract_version=p.MASTER_CONTRACT,
    ))
    return outcome, provider


@pytest.fixture(scope="module")
def sent():
    outcome, provider = _run()
    assert outcome.artifact is not None, (outcome.disposition, outcome.findings[-2:])
    return outcome, provider


def _strict_valid(answer: dict, schema: dict) -> bool:
    """Admitted by the wire: the strict form validates and the server's grade passes."""
    strict = _to_openai_strict_schema(schema)
    from tests.contract_conformance.harness import to_strict_instance

    wire = to_strict_instance(answer, strict)
    if not Draft202012Validator(strict).is_valid(wire):
        return False
    restored = _restore_strict_optional_omissions(wire, schema)
    return not answer_schema_violations(AUTHOR, restored, schema)


def _translation_slots(answer: Any, path=()) -> list[tuple]:
    """Every (location, language) of a translation the answer carries, in either wire form."""
    found = []
    if isinstance(answer, dict):
        if set(answer) == {"en", *TRANSLATION_KEYS}:
            return [(path, key) for key in TRANSLATION_KEYS]
        for key, value in answer.items():
            found += _translation_slots(value, (*path, key))
    elif isinstance(answer, list):
        for index, value in enumerate(answer):
            found += _translation_slots(value, (*path, index))
    return found


def _without(answer: dict, location: tuple, key: str) -> dict:
    damaged = deepcopy(answer)
    node = damaged
    for part in location:
        node = node[part]
    node.pop(key)
    return damaged


# ── 2. an answer missing any language for any text is not wire-valid ─────────


def test_the_fixture_answer_is_wire_valid(sent):
    _, provider = sent
    assert _strict_valid(provider.answer, provider.request.tool_schema)


def test_an_answer_with_no_translation_at_all_is_not_wire_valid(sent):
    """The staging answer: English plan, translations (almost) all left out."""
    _, provider = sent
    answer = deepcopy(provider.answer)
    if isinstance(answer.get("presentation_texts"), list):
        answer["presentation_texts"] = []  # the list form: nothing translated
    for location, key in _translation_slots(answer.get("plan")):
        answer = _without(answer, ("plan", *location), key)
    assert not _strict_valid(answer, provider.request.tool_schema)


def test_an_answer_missing_one_language_of_one_text_is_not_wire_valid(sent):
    _, provider = sent
    answer, schema = provider.answer, provider.request.tool_schema
    slots = _translation_slots(answer.get("plan"))
    rows = answer.get("presentation_texts")
    if isinstance(rows, list):  # the list form: one text's entry left out
        assert rows, "the fixture listed no text"
        assert not _strict_valid({**answer, "presentation_texts": rows[1:]}, schema)
    assert slots, "the AUTHOR wire carries no four-language text"
    for location, key in slots:
        assert not _strict_valid(_without(answer, ("plan", *location), key), schema), (location, key)


def test_the_free_list_is_not_a_second_source(sent):
    _, provider = sent
    assert "presentation_texts" not in provider.request.tool_schema["properties"]
    assert "presentation_texts" not in provider.answer


# ── 3. the split: the English plan, one pair per leaf, coverage complete ─────


def test_the_split_gives_the_english_plan_and_complete_coverage(sent):
    from app.features.plan_generation.application.llm_functions import SERVER_PLAN_ACTIONS, split_four_language_answer
    from app.features.plan_generation.domain.entities import GeneratedPlan

    outcome, provider = sent
    english, rows = split_four_language_answer(provider.answer)
    assert "presentation_texts" not in english
    # Every presented leaf is a plain string again: today's shape.
    for path, text in p.presentation_texts(english["plan"]).items():
        assert isinstance(text, str), path
    GeneratedPlan.model_validate({**english["plan"], "actions": dict(SERVER_PLAN_ACTIONS)})
    # Every presented plan text has its four languages; the only other rows are the doctor-facing review texts
    # (disclosures, the safety review's prose, open requirements) written four-language on the same wire (A-04).
    plan_texts = set(p.presentation_texts(english["plan"]).values())
    review_texts = {str(row.get("text") or "") for row in english.get("localized_disclosures") or []} | set(
        p.review_requirement_texts(english.get("statements") or []))
    assert plan_texts <= {row["en"] for row in rows} <= plan_texts | review_texts
    coverage = outcome.artifact["plan_presentations"]["author_coverage"]
    assert coverage["complete"] is True and coverage["texts"] > 0, coverage
    states = {lang: row["state"] for lang, row in outcome.artifact["plan_presentations"]["presentations"].items()}
    assert states == dict.fromkeys(p.LANGUAGES, "READY"), states


def test_a_legacy_answer_with_a_list_is_read_once():
    from app.features.plan_generation.application.llm_functions import split_four_language_answer

    legacy = {"plan": {"phases": [{"goal": "Rise."}]},
              "presentation_texts": [{"en": "Rise.", "ru": "Вставать.", "uz": "Turish.", "uz_cyrl": "Туриш."}]}
    english, rows = split_four_language_answer(legacy)
    assert english == {"plan": {"phases": [{"goal": "Rise."}]}}
    assert rows == legacy["presentation_texts"]
    assert legacy["presentation_texts"], "the recorded answer is not mutated"


# ── 1. the wrapped leaves are exactly the presented leaves ───────────────────


def _string_for(node: dict, counter: itertools.count) -> str:
    pattern = node.get("pattern")
    if pattern and pattern != r"\S":
        from hypothesis import find, settings
        from hypothesis.strategies import from_regex

        return find(from_regex(pattern, fullmatch=True), lambda _: True, settings=settings(database=None))
    return f"Text {next(counter)} words"


def _instance(node: Any, choice: int, counter: itertools.count, clock: bool) -> Any:
    """One plan the wire admits: every property present, two rows per list,
    anyOf branch `choice` (or the last one there is) at every alternative."""
    if not isinstance(node, dict):
        return None
    if "anyOf" in node:
        options = [o for o in node["anyOf"] if isinstance(o, dict)]
        concrete = [o for o in options if o.get("type") != "null" and o.get("enum") != [""]] or options
        return _instance(concrete[min(choice, len(concrete) - 1)], choice, counter, clock)
    if "const" in node:
        return node["const"]
    if node.get("enum"):
        return node["enum"][min(choice, len(node["enum"]) - 1)]
    kind = node.get("type")
    if isinstance(kind, list):
        kind = next(k for k in kind if k != "null")
    if kind == "object" or "properties" in node:
        props = node.get("properties") or {}
        if set(props) == {"en", *TRANSLATION_KEYS}:
            english = "08:00" if clock else _string_for(props["en"], counter)
            return {"en": english, **{key: f"Матн {next(counter)}" for key in TRANSLATION_KEYS}}
        return {key: _instance(child, choice, counter, clock) for key, child in props.items()}
    if kind == "array":
        count = max(int(node.get("minItems") or 0), min(2, node.get("maxItems", 2)))
        return [_instance(node.get("items") or {}, choice, counter, clock) for _ in range(count)]
    if kind == "integer":
        return int(node.get("minimum", 1))
    if kind == "number":
        return float(node.get("minimum", 1))
    if kind == "boolean":
        return bool(choice % 2)
    if kind == "string":
        return _string_for(node, counter)
    return None


def _four_language_leaves(value: Any, path=()) -> dict[str, str]:
    if isinstance(value, dict):
        if set(value) == {"en", *TRANSLATION_KEYS}:
            return {".".join(map(str, path)): value["en"]}
        out = {}
        for key, child in value.items():
            out.update(_four_language_leaves(child, (*path, key)))
        return out
    if isinstance(value, list):
        out = {}
        for index, child in enumerate(value):
            out.update(_four_language_leaves(child, (*path, index)))
        return out
    return {}


@pytest.mark.parametrize("clock", [False, True], ids=["time-label", "clock-time"])
@pytest.mark.parametrize("choice", [0, 1, 2])
def test_the_wrapped_leaves_are_exactly_the_presented_leaves(sent, choice, clock):
    from app.features.plan_generation.application.llm_functions import split_four_language_answer

    _, provider = sent
    plan_schema = provider.request.tool_schema["properties"]["plan"]
    plan = _instance(plan_schema, choice, itertools.count(), clock)
    assert Draft202012Validator(plan_schema).is_valid(plan), sorted(
        e.message for e in Draft202012Validator(plan_schema).iter_errors(plan))[:3]
    wrapped = _four_language_leaves(plan)
    english, rows = split_four_language_answer({"plan": plan})
    presented = p.presentation_texts(english["plan"])
    expected = {path for path, text in wrapped.items() if p.presented_value(path.split("."), text)}
    assert set(presented) == expected, (sorted(set(presented) - expected), sorted(expected - set(presented)))
    assert len(rows) == len([t for t in wrapped.values() if t.strip()])


def test_no_identifier_is_ever_wrapped(sent):
    _, provider = sent
    plan = _instance(provider.request.tool_schema["properties"]["plan"], 0, itertools.count(), False)
    wrapped = set(_four_language_leaves(plan))
    for path in wrapped:
        leaf = re.sub(r"\.\d+", "", path).rsplit(".", 1)[-1]
        assert not (leaf.endswith("_id") or leaf.endswith("_ids") or leaf in {
            "dose_times", "claim_path", "exercise_id", "need_id", "evidence_pmids", "start_date",
            "dose", "medication", "untranslated_terms", "verdict", "decision"}), path


# ── 4. the registry stays the authority for a bound exercise text ────────────


def test_an_authors_translation_of_a_registry_name_is_never_presented():
    def author_translates_the_registry_name(answer):
        exercise = answer["plan"]["phases"][0]["exercises"][0]
        exercise["name"] = {"en": "Bench exercise 0", "ru": "Авторское имя", "uz": "Muallif nomi",
                            "uz_cyrl": "Муаллиф номи"}
        return answer

    outcome, provider = _run(author_translates_the_registry_name)
    assert provider.answer["plan"]["phases"][0]["exercises"][0].get("exercise_id") == "BENCH-EX-0000"
    master = outcome.artifact["clinical_master"]
    binding = master["registry_text_bindings"]["phases.0.exercises.0.name"]
    assert binding["state"] == "BOUND", binding
    views = outcome.artifact["plan_presentations"]
    for lang, key, reviewed in (("ru", "ru", "Стендовое упражнение 0"), ("uz", "uz", "Sinov mashqi 0"),
                                ("uz-cyrl", "uz_cyrl", "Синов машқи 0")):
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        body = p.materialize_presentation(master, row, expected_language=lang)
        assert body["phases"][0]["exercises"][0]["name"] == reviewed
        assert "phases.0.exercises.0.name" not in row["text_by_path"]
