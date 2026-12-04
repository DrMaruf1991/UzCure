"""Synthetic transport fidelity only; no clinical translation acceptance."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.llm_functions import (
    GROUNDED_REHAB_PLAN_SCHEMA, PRESENTATION_TEXT_KEYS, split_four_language_answer,
    with_four_language_texts, with_presentation_fidelity,
)
from app.features.plan_generation.application.plan_presentations import (
    derive_presentations, make_master, master_revision_of, presentation_text_pairs, presentation_texts,
)
from app.features.plan_generation.infrastructure.fixture_provider import _author_answer, _verify_answer
from app.features.plan_generation.infrastructure.schema_synthesis import synthesise

BASE = {"type": "object", "required": ["contract_version"],
        "properties": {"contract_version": {"type": "string"}}}


def request(schema, payload):
    return SimpleNamespace(tool_schema=schema, user_message=json.dumps(payload), system=[])


def authored():
    """The fixture's AUTHOR answer on the four-language wire, split as the server splits it."""
    schema = with_four_language_texts(GROUNDED_REHAB_PLAN_SCHEMA)
    english, rows = split_four_language_answer(
        _author_answer(request(schema, {"target_language": "en"}), synthesise(schema)))
    return {**english, "pairs": presentation_text_pairs(rows)}


def judged(pairs):
    rows = [{"id": f"p{i}", "en": english,
             **{key: values.get(lang, "") for lang, key in PRESENTATION_TEXT_KEYS.items()}}
            for i, (english, values) in enumerate(pairs.items())]
    schema = with_presentation_fidelity(BASE, [row["id"] for row in rows])
    answer = _verify_answer(request(schema, {"shared_context": {"presentation_texts": rows}}), synthesise(schema))
    judged_by_id = {r["id"]: r for r in answer["presentation_fidelity"]}  # S8 wire: one row per ID
    fidelity = {row["en"]: {lang: judged_by_id[row["id"]][key]
                              for lang, key in PRESENTATION_TEXT_KEYS.items()} for row in rows}
    return fidelity


def test_author_writes_every_final_plan_text_in_four_languages():
    answer = authored()
    pairs = answer["pairs"]
    assert set(presentation_texts(answer["plan"]).values()) <= set(pairs)
    assert all(set(row) == set(PRESENTATION_TEXT_KEYS) for row in pairs.values())


@pytest.mark.parametrize("requested", ["en", "ru", "uz", "uz-cyrl"])
def test_embedded_fixture_answers_produce_four_ready_views(requested):
    answer = authored()
    pairs = answer["pairs"]
    views = derive_presentations(master=make_master(answer["plan"]), requested=requested,
                                 pairs=pairs, fidelity=judged(pairs))
    assert {row["state"] for row in views["presentations"].values()} == {"READY"}


@pytest.mark.parametrize("damage", ["missing_translation", "missing_judgment", "false_judgment", "wrong_script", "changed_number", "changed_text"])
def test_invalid_fixture_evidence_is_withheld_or_explicitly_held(damage):
    answer = authored()
    pairs = answer["pairs"]
    english = next(text for text in pairs if "14" in text)
    pairs = deepcopy(pairs)
    if damage == "missing_translation":
        pairs[english].pop("ru")
    elif damage == "wrong_script":
        pairs[english]["ru"] = "English 14 fixture"
    elif damage == "changed_number":
        pairs[english]["ru"] = pairs[english]["ru"].replace("14", "15")
    elif damage == "changed_text":
        pairs[english]["ru"] += " изменено"
    fidelity = judged(pairs)
    if damage == "missing_judgment":
        fidelity.pop(english)
    elif damage == "false_judgment":
        fidelity[english]["ru"] = False
    master = make_master(answer["plan"])
    views = derive_presentations(master=master, requested="ru",
                                 pairs=pairs, fidelity=fidelity)
    if damage in {"missing_judgment", "false_judgment", "changed_text"}:
        from app.features.plan_generation.application.presentation_authority import require_requested_presentation
        from app.features.plan_generation.domain.errors import JobNotApprovable
        row = views["presentations"]["ru"]
        assert row["state"] == "READY" and row.get("held_paths")
        assert all(detail["problem"] == "semantic_fidelity_not_verified" for detail in row["held_paths"].values())
        result = {**answer["plan"], "__meta": {"artifact": {
            "clinical_master": master, "plan_presentations": views}}}
        with pytest.raises(JobNotApprovable) as refused:
            require_requested_presentation(result)
        assert refused.value.reason == "PRESENTATION_TEXT_HELD"
        return
    assert views["presentations"]["ru"]["state"] == "UNVERIFIED"
    assert views["presentations"]["ru"]["text_by_path"] == {}


def test_registry_pair_mismatch_is_not_published_even_with_true_judgment():
    answer = authored()
    master = make_master(answer["plan"])
    pairs = answer["pairs"]
    path = "phases.0.exercises.0.name"
    english = answer["plan"]["phases"][0]["exercises"][0]["name"]
    master["registry_text_bindings"][path] = {
        "registry_id": "synthetic", "registry_content_sha256": "synthetic-digest",
        "state": "BOUND", "text_by_language": {"en": english, **pairs[english]},
    }
    master["revision"] = master_revision_of(master)
    pairs = deepcopy(pairs)
    pairs[english]["ru"] += " изменено"
    fidelity = judged(pairs)
    fidelity[english]["ru"] = True
    views = derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=fidelity)
    # candidate 44 (Fable C41 F1): the reviewed registry text is presented by its registry
    # identity; the author's altered rendering is never what the locale shows, and the
    # judgement of that rendering does not publish it.
    row = views["presentations"]["ru"]
    assert row["state"] == "READY", row
    assert path not in row["text_by_path"]
    assert row["registry_verified"][path] == "synthetic-digest"
