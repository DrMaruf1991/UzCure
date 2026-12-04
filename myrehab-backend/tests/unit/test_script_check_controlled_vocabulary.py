"""Contract: the script check governs PROSE, never controlled vocabulary.

RC-26, proven on live jobs 6e483a43 (RU) and 432df39d (UZ-Cyrillic), 2026-08-30.
`script_mismatch_paths` demanded target-script text from three Exercise fields
whose values are a closed set of fixed Latin tokens:

    laterality        "left" | "right" | "bilateral"
    assistance_level  "independent" | "supervised" | "assisted" | "dependent"
    weight_bearing    "NWB" | "PWB" | "WBAT" | "FWB"

No output can satisfy both rules: the writer would have to emit an invalid enum
to pass the language gate. Every Cyrillic-target generation that populated these
optional fields retried until its budget was gone and died LANGUAGE_MISMATCH;
runs where the model happened to omit them passed - which is precisely why the
failure presented as flaky rather than deterministic, and why only the two
Cyrillic languages were affected (for a Latin target the values are already
"correct" by accident).

These fields are typed `str`, not Literal, so type introspection cannot find
them; they must be named. This test pins all three, and pins that real prose is
still checked.
"""

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    looks_compliant,
    script_mismatch_paths,
)

CYRILLIC_TARGETS = [PlanLanguage.RU, PlanLanguage.UZ_CYRILLIC]


def _plan(**exercise_overrides):
    exercise = {
        "name": "Подъём прямой ноги",
        "frequency": "Три раза в день",
        "notes": "Выполнять лёжа на спине",
        "has_video": False,
    }
    exercise.update(exercise_overrides)
    return {
        "phases": [
            {
                "phase_number": 1,
                "phase_name": "Фаза 1 — ранняя",
                "duration": "Первая неделя после операции",
                "goal": "Контроль боли и восстановление объёма движений",
                "exercises": [exercise],
            }
        ],
        "safety_alerts": [{"alert": "Прекратите упражнения и обратитесь к врачу"}],
    }


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
@pytest.mark.parametrize(
    "field,value",
    [
        ("laterality", "right"),
        ("assistance_level", "supervised"),
        ("weight_bearing", "WBAT"),
    ],
)
def test_controlled_vocabulary_is_not_a_language_violation(language, field, value):
    """The exact live shape: a correct Cyrillic plan whose exercise carries one
    controlled-vocabulary token must NOT be reported as wrong-script."""

    assert script_mismatch_paths(_plan(**{field: value}), language) == []


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
def test_all_three_together_still_pass(language):
    plan = _plan(laterality="right", assistance_level="independent", weight_bearing="PWB")

    assert script_mismatch_paths(plan, language) == []


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
def test_real_prose_in_the_wrong_script_is_still_caught(language):
    """The negative control. The gate's actual purpose is unchanged: a human
    field written in the wrong script is still a violation, and adding the
    controlled-vocabulary exemption must not have loosened it."""

    plan = _plan(laterality="right")
    plan["phases"][0]["goal"] = "Pain control and range of motion recovery"

    assert "phases.0.goal" in script_mismatch_paths(plan, language)


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
def test_a_wrong_script_exercise_name_is_still_caught(language):
    """Exercise NAME is prose and stays governed - only the enum-like siblings
    are exempt."""

    plan = _plan(name="Straight Leg Raise", weight_bearing="WBAT")

    assert "phases.0.exercises.0.name" in script_mismatch_paths(plan, language)


def test_latin_target_is_unaffected():
    plan = _plan(
        name="Straight leg raise",
        frequency="Three times daily",
        notes="Perform lying supine",
        laterality="right",
        weight_bearing="WBAT",
    )
    plan["phases"][0]["phase_name"] = "Phase 1 early"
    plan["phases"][0]["duration"] = "First week after surgery"
    plan["phases"][0]["goal"] = "Pain control and range of motion"
    plan["safety_alerts"][0]["alert"] = "Stop the exercise and contact the doctor"

    assert script_mismatch_paths(plan, PlanLanguage.EN) == []


def test_looks_compliant_agrees_end_to_end_russian():
    """The whole gate, not just the path walker: a correct Russian plan carrying
    controlled vocabulary must be accepted."""

    import json

    assert looks_compliant(
        json.dumps(_plan(weight_bearing="WBAT"), ensure_ascii=False), PlanLanguage.RU
    )


def test_looks_compliant_agrees_end_to_end_uzbek_cyrillic():
    """Same, for Uzbek-Cyrillic. Its prose must carry Uzbek-only Cyrillic letters
    (ў/қ/ғ/ҳ) - shared-script Russian text is correctly rejected as the wrong
    language, which is a separate contract this test must not blur."""

    import json

    plan = _plan(weight_bearing="WBAT")
    plan["phases"][0]["phase_name"] = "Босқич 1 — эрта давр"
    plan["phases"][0]["duration"] = "Жарроҳликдан кейинги биринчи ҳафта"
    plan["phases"][0]["goal"] = "Оғриқни назорат қилиш ва ҳаракат ҳажмини тиклаш"
    plan["phases"][0]["exercises"][0]["name"] = "Тўғри оёқни кўтариш"
    plan["phases"][0]["exercises"][0]["frequency"] = "Кунига уч марта"
    plan["phases"][0]["exercises"][0]["notes"] = "Чалқанча ётган ҳолда бажаринг"
    plan["safety_alerts"][0]["alert"] = "Машқни тўхтатинг ва шифокорга мурожаат қилинг"

    assert looks_compliant(json.dumps(plan, ensure_ascii=False), PlanLanguage.UZ_CYRILLIC)


# ---------------------------------------------------------------------------
# RC-26 RECURRED. Live job 881063ca (ru, 2026-09-02).
#
# `media_state` was added to Exercise after the three fields above were
# exempted. Nobody added it to the list, so the identical defect returned: a
# complete, clinically correct Russian plan was authored, rejected
# LANGUAGE_MISMATCH on ten paths -- every one of them
# `phases.N.exercises.M.media_state` -- which forced a fallback from the
# segmented writer to monolithic re-authoring, which retried twice and failed
# the same way. 22.8 minutes, 16 LLM calls, $2.78, no plan. English was
# unaffected because an English plan is Latin throughout.
#
# The fix is therefore not "add media_state". It is that the exemption is now
# DERIVED from the domain model: any field annotated `Literal[...]` of strings
# is a closed Latin set by construction and is exempt the moment it is
# declared. These tests pin the instance AND the derivation.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
@pytest.mark.parametrize("value", ["available", "not_required", "unavailable"])
def test_media_state_is_not_a_language_violation(language, value):
    """The exact live failure of job 881063ca."""

    assert script_mismatch_paths(_plan(media_state=value), language) == []


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
def test_the_live_failure_shape_of_job_881063ca(language):
    """Ten exercises each carrying media_state, as production actually sent it.

    This plan was rejected on ten paths and cost a full generation. It must now
    pass unflagged."""

    plan = _plan()
    template = plan["phases"][0]["exercises"][0]
    plan["phases"][0]["exercises"] = [
        {**template, "media_state": "unavailable", "origin": "registry"} for _ in range(10)
    ]

    assert script_mismatch_paths(plan, language) == []


@pytest.mark.parametrize("language", CYRILLIC_TARGETS)
def test_media_state_does_not_loosen_the_prose_gate(language):
    """Negative control for the new exemption specifically."""

    plan = _plan(media_state="unavailable", notes="Perform while lying on your back")

    assert "phases.0.exercises.0.notes" in script_mismatch_paths(plan, language)


def test_every_literal_field_in_the_plan_tree_is_exempt_by_derivation():
    """The anti-recurrence contract.

    RC-26 happened twice because the exemption was a hand-written list and a new
    controlled-vocabulary field was added without touching it. Any field whose
    annotation is a `Literal` of strings can only ever hold fixed Latin tokens,
    so it must be exempt WITHOUT anyone remembering to name it -- and on ANY
    model, not just Exercise, because the next one will not be on Exercise.

    If this fails, someone added a Literal field the derivation does not reach,
    which is the exact condition that cost $2.78 on 2026-09-02."""

    import typing

    from pydantic import BaseModel

    from app.features.plan_generation.domain import entities
    from app.features.plan_generation.infrastructure.language_check import (
        _CONTROLLED_VOCABULARY_KEYS,
    )

    def literal_str_fields(model):
        return {
            name
            for name, field in model.model_fields.items()
            for candidate in (field.annotation, *typing.get_args(field.annotation))
            if typing.get_origin(candidate) is typing.Literal
            and all(isinstance(v, str) for v in typing.get_args(candidate))
        }

    seen, found = set(), set()
    pending = [
        o for o in vars(entities).values() if isinstance(o, type) and issubclass(o, BaseModel)
    ]
    while pending:
        model = pending.pop()
        if model in seen:
            continue
        seen.add(model)
        found |= literal_str_fields(model)
        for field in model.model_fields.values():
            for ann in (field.annotation, *typing.get_args(field.annotation)):
                for inner in (ann, *typing.get_args(ann)):
                    if isinstance(inner, type) and issubclass(inner, BaseModel):
                        pending.append(inner)

    assert "media_state" in found, "media_state is the field that caused this - model moved?"
    assert found <= _CONTROLLED_VOCABULARY_KEYS, (
        f"controlled-vocabulary fields not exempt: {sorted(found - _CONTROLLED_VOCABULARY_KEYS)}"
    )


def test_the_derivation_never_shadows_a_prose_field():
    """The safety condition that makes a GLOBAL derivation legitimate.

    Exempting by field NAME across the whole tree is only sound while no name is
    a closed Latin vocabulary on one model and free clinical text on another. If
    that ever becomes false, the derivation would silently stop checking real
    prose -- a worse failure than the one it fixes."""

    import typing

    from pydantic import BaseModel

    from app.features.plan_generation.domain import entities

    literal_names, prose_names = {}, {}
    seen = set()
    pending = [
        o for o in vars(entities).values() if isinstance(o, type) and issubclass(o, BaseModel)
    ]
    while pending:
        model = pending.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, field in model.model_fields.items():
            is_literal = any(
                typing.get_origin(c) is typing.Literal
                and all(isinstance(v, str) for v in typing.get_args(c))
                for c in (field.annotation, *typing.get_args(field.annotation))
            )
            (literal_names if is_literal else prose_names).setdefault(name, set()).add(
                model.__name__
            )
            for ann in (field.annotation, *typing.get_args(field.annotation)):
                for inner in (ann, *typing.get_args(ann)):
                    if isinstance(inner, type) and issubclass(inner, BaseModel):
                        pending.append(inner)

    collisions = sorted(set(literal_names) & set(prose_names))
    assert not collisions, (
        "these names are controlled vocabulary on one model and free text on "
        f"another, so exempting by name would stop checking real prose: {collisions}"
    )
