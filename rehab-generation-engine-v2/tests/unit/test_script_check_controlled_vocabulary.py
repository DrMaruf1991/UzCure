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
    observed_script,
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


def test_the_script_check_agrees_end_to_end_russian():
    """The field walk and the aggregate reading together: a correct Russian plan
    carrying controlled vocabulary is accepted by both."""

    import json

    plan = _plan(weight_bearing="WBAT")
    assert script_mismatch_paths(plan, PlanLanguage.RU) == []
    assert observed_script(json.dumps(plan, ensure_ascii=False)) == "cyrillic"


def test_the_script_check_agrees_end_to_end_uzbek_cyrillic():
    """Same, for Uzbek-Cyrillic (script only; telling Russian from Uzbek inside
    the Cyrillic script is not this check's question)."""

    import json

    plan = _plan(weight_bearing="WBAT")
    plan["phases"][0]["phase_name"] = "Босқич 1 — эрта давр"
    plan["phases"][0]["duration"] = "Жарроҳликдан кейинги биринчи ҳафта"
    plan["phases"][0]["goal"] = "Оғриқни назорат қилиш ва ҳаракат ҳажмини тиклаш"
    plan["phases"][0]["exercises"][0]["name"] = "Тўғри оёқни кўтариш"
    plan["phases"][0]["exercises"][0]["frequency"] = "Кунига уч марта"
    plan["phases"][0]["exercises"][0]["notes"] = "Чалқанча ётган ҳолда бажаринг"
    plan["safety_alerts"][0]["alert"] = "Машқни тўхтатинг ва шифокорга мурожаат қилинг"

    assert script_mismatch_paths(plan, PlanLanguage.UZ_CYRILLIC) == []
    assert observed_script(json.dumps(plan, ensure_ascii=False)) == "cyrillic"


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
    from app.features.plan_generation.infrastructure.language_check import _CONTROLLED_VOCABULARY_PAIRS

    # Exempt everywhere, or - for a name that is also prose elsewhere - exempt on
    # the model that makes it a Literal (test_the_derivation_never_shadows_a_prose_field).
    paired = {name for _, name in _CONTROLLED_VOCABULARY_PAIRS}
    missing = found - _CONTROLLED_VOCABULARY_KEYS - paired
    assert not missing, f"controlled-vocabulary fields not exempt: {sorted(missing)}"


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

    # A name that is a Literal on one model and prose on another (reason, source
    # since 2026-10-09) must never be exempt by NAME: that would silently stop
    # checking the prose. It is exempt only under the Literal model's parent key.
    from app.features.plan_generation.infrastructure.language_check import (
        _CONTROLLED_VOCABULARY_KEYS,
        _CONTROLLED_VOCABULARY_PAIRS,
    )

    collisions = sorted(set(literal_names) & set(prose_names))
    shadowing = [name for name in collisions if name in _CONTROLLED_VOCABULARY_KEYS]
    assert not shadowing, f"exempting these by name would stop checking real prose: {shadowing}"
    assert all(any(name == n for _, n in _CONTROLLED_VOCABULARY_PAIRS) for name in collisions), collisions


def test_a_colliding_name_is_checked_as_prose_and_exempt_only_on_its_literal_model():
    """Patient-facing prose named `reason` (why to avoid a food) is checked; the
    closed vocabulary `drug_interactions[].source` is not (fails on 1adf018:
    the name-based exemption skipped the prose)."""
    from app.features.plan_generation.infrastructure.language_check import walk_prose_fields

    plan = {
        "diet_plan": {"foods_to_avoid": [{"food": "Грейпфрут", "reason": "Interacts with warfarin"}]},
        "drug_interactions": [{"source": "ai_extension", "description": "Варфарин"}],
    }
    walked = dict(walk_prose_fields(plan))
    assert walked.get("diet_plan.foods_to_avoid.0.reason") == "Interacts with warfarin"
    assert "drug_interactions.0.source" not in walked
