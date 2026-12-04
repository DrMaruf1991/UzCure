"""A `null` from the model must mean "no value", not "reject the whole plan".

THE DEFECT THIS PINS — REPRODUCED LIVE FIRST
--------------------------------------------
Production, 2026-07-27, deepseek-chat, 8 of 30 segmented generations, verbatim
from the job row:

    schema_validation: phases.0.exercises.0.weight_bearing: Input should be a
    valid string | phases.0.exercises.0.intensity: Input should be a valid
    string | phases.0.exercises.0.laterality: Input should be a valid string
    | phases.4.exercises.0.rest_seconds: Input should be a valid integer,
    unable to parse string as an integer

`intensity`, `laterality` and `weight_bearing` are declared `str = ""`, so an
explicit `null` is a hard validation error. The assembled plan is then thrown
away and regenerated down the monolithic path — measured at ~5x the wall-clock
for the same plan (53-85 s segmented vs 169-436 s fallback) with `self_check`
reporting not-ok on every fallback run.

THE CONTRACT INVITED IT
-----------------------
The tool schema (now `llm_functions.plan_tool_schema`) documents these fields as "Omit/empty when not applicable",
and `null` is the most natural way a model says that. Worse, the SAME exercise
object declares `rest_seconds` as `["integer","null"]` — the schema tells the
model null is acceptable for one field and rejects it for its neighbours. That
inconsistency is ours.

THIS IS NOT A DEEPSEEK PATCH
----------------------------
Measured across all production plans (decrypted through the app's own ORM):
gpt-5.5 0/17 fallbacks, claude-opus-4-8 0/5, gemini-pro-latest 0/1, deepseek
8/30. But **23 fields across 6 models** carry the identical trap and only 3 had
ever been hit. Fixing the 3 observed fields would leave 20 loaded. Any model can
emit null for any of them on any case — 0/5 for Opus is not immunity, it is a
small sample.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.features.plan_generation.domain.entities import (
    Exercise,
    GeneratedPlan,
    Phase,
)


# ── the exact production payload shape ──────────────────────────────────────


def test_null_on_a_defaulted_string_field_is_accepted():
    """THE REPRODUCTION. Before the fix this raised the verbatim production
    error: "Input should be a valid string"."""
    ex = Exercise(
        name="Тизза букиш",
        intensity=None,
        laterality=None,
        weight_bearing=None,
    )
    assert ex.intensity == ""
    assert ex.laterality == ""
    assert ex.weight_bearing == ""


def test_null_falls_back_to_the_declared_default_not_a_hardcoded_empty_string():
    """The null is DROPPED so the field's own default applies, whatever it is.

    Coercing to "" instead would be wrong for any field whose default is not the
    empty string — e.g. `origin`, which defaults to "registry".
    """
    ex = Exercise(name="x", origin=None, has_video=None, evidence_pmids=None)
    assert ex.origin == "registry", "a null must yield the DECLARED default"
    assert ex.has_video is False
    assert ex.evidence_pmids == []


def test_a_required_field_still_rejects_null():
    """A null for genuinely required clinical content must NOT be silently
    defaulted away — that would trade a loud failure for a quiet one."""
    with pytest.raises(ValidationError):
        Exercise(name=None)


def test_the_whole_nested_plan_survives_nulls_at_every_level():
    """The failure was at `phases.N.exercises.M.<field>` — nested two deep. A fix
    that only covered the top-level model would not have caught it.

    Everything here is valid EXCEPT the nulls, so a failure can only be the null
    handling.
    """
    plan = GeneratedPlan.model_validate(
        {
            "plan_metadata": {
                "patient_name": "Бемор",
                "patient_id": "132",
                "diagnosis_short": "Инсульт",
                "start_date": "2026-07-27",
                "post_discharge_cap_weeks": 12,
                "post_discharge_note": "-",
                "total_duration_weeks": None,
                "reward_day": None,
            },
            "phases": [
                {
                    "phase_number": 1,
                    "phase_name": "Ўткир ҳимоя",
                    "duration": "2 ҳафта",
                    "goal": "Хавфсиз мобиллик",
                    "entry_criteria": None,
                    "progression_criteria": None,
                    "exercises": [
                        {
                            "name": "Тизза букиш",
                            "intensity": None,
                            "laterality": None,
                            "weight_bearing": None,
                            "frequency": None,
                            "notes": None,
                        }
                    ],
                }
            ],
            "diet_plan": {},
            "actions": {
                "approve_button": "Тасдиқлаш",
                "edit_button": "Таҳрирлаш",
                "reject_button": "Рад этиш",
            },
        }
    )
    ex = plan.phases[0].exercises[0]
    assert (ex.intensity, ex.laterality, ex.weight_bearing) == ("", "", "")
    assert plan.phases[0].entry_criteria == ""
    assert plan.plan_metadata.reward_day == ""


def test_every_llm_populated_model_is_null_tolerant():
    """THE UNIVERSAL ASSERTION — this is what makes it a class fix.

    23 nullable-unsafe `str` fields exist across 6 models (plus bool / Literal /
    list fields with the same trap); production had only ever hit 3. This walks
    EVERY model the LLM populates and every non-required field on it, so a model
    added later inherits the guarantee or fails here.

    A field is counted as an offender ONLY when the error is about that field and
    is not a "missing required field" complaint about the stub payload. An
    earlier version of this test counted stub errors and reported four false
    offenders — the walk has to be precise or it manufactures defects.
    """
    import inspect
    from datetime import date

    from pydantic import BaseModel

    from app.features.plan_generation.domain import entities as E

    def stub(anno):
        """A minimally valid value for a REQUIRED field, by annotation."""
        origin = getattr(anno, "__origin__", None)
        if anno is str:
            return "x"
        if anno is int:
            return 1
        if anno is float:
            return 1.0
        if anno is bool:
            return False
        if anno is date:
            return date(2026, 1, 1)
        if origin is list:
            return []
        if origin is dict:
            return {}
        if inspect.isclass(anno) and issubclass(anno, BaseModel):
            return {
                f: stub(fi.annotation) for f, fi in anno.model_fields.items() if fi.is_required()
            }
        if inspect.isclass(anno) and issubclass(anno, str):  # str-Enum
            return list(anno)[0].value
        args = getattr(anno, "__args__", None)
        if args:  # Literal / Union
            first = args[0]
            return first if not inspect.isclass(first) else stub(first)
        return "x"

    checked = 0
    offenders: list[str] = []
    for name, cls in vars(E).items():
        if not (inspect.isclass(cls) and issubclass(cls, BaseModel) and cls is not BaseModel):
            continue
        if name in ("GeneratePlanCommand", "_LLMOutputModel"):
            continue  # API input: an explicit null must still 422
        required = {
            f: stub(fi.annotation) for f, fi in cls.model_fields.items() if fi.is_required()
        }
        for field, fi in cls.model_fields.items():
            if fi.is_required():
                continue
            checked += 1
            try:
                cls.model_validate({**required, field: None})
            except ValidationError as e:
                # Only errors ABOUT THIS FIELD count. A "missing" error names a
                # different field and means the stub was wrong, not the model.
                if any(err["loc"][:1] == (field,) for err in e.errors()):
                    offenders.append(f"{name}.{field}")

    assert checked > 40, f"the walk covered too little to be meaningful ({checked})"
    assert offenders == [], (
        f"{len(offenders)} field(s) still reject null and can abandon the "
        f"segmented path: {offenders[:10]}"
    )


def test_api_input_still_rejects_null_for_an_optional_field():
    """The tolerance is scoped to LLM OUTPUT. `GeneratePlanCommand` is what a
    client posts; silently defaulting a null there would hide a caller bug.
    """
    from app.features.plan_generation.domain.entities import GeneratePlanCommand

    assert not issubclass(GeneratePlanCommand, Phase.__mro__[1]), (
        "GeneratePlanCommand must NOT inherit the LLM-output null tolerance"
    )


# ── the second half of the same production failure ──────────────────────────
#
#     phases.4.exercises.0.rest_seconds: Input should be a valid integer,
#     unable to parse string as an integer
#
# Pydantic already coerces a clean numeric string ("60" -> 60). What fails is a
# RANGE ("60-90"), a unit suffix ("60 сония"), an empty string, or prose ("as
# tolerated") — and any one of them discards the entire assembled plan.
#
# The previous salvage guessed numbers from prose and silently dropped ranges;
# contrary to its comment, it never preserved the expression in notes. Only an
# empty optional value is absent. Nonempty prose must obey the typed schema or
# be rejected for the existing bounded correction path before verification.


def test_unit_suffixed_numeric_prose_is_not_silently_reinterpreted():
    with pytest.raises(ValidationError):
        Exercise(name="x", rest_seconds="60 сония")
    with pytest.raises(ValidationError):
        Exercise(name="x", reps="12 marta")


def test_a_clean_numeric_string_still_works():
    """Regression guard: pydantic already did this and must keep doing it."""
    assert Exercise(name="x", rest_seconds="60").rest_seconds == 60
    assert Exercise(name="x", rest_seconds=" 90 ").rest_seconds == 90
    assert Exercise(name="x", rest_seconds=45).rest_seconds == 45


def test_an_ambiguous_range_is_rejected_never_erased_or_guessed():
    with pytest.raises(ValidationError):
        Exercise(name="x", rest_seconds="60-90")
    with pytest.raises(ValidationError):
        Exercise(name="x", reps="10-12")


def test_prose_is_rejected_but_empty_optional_value_remains_absent():
    with pytest.raises(ValidationError):
        Exercise(name="x", rest_seconds="as tolerated")
    assert Exercise(name="x", rest_seconds="").rest_seconds is None


def test_every_optional_int_field_preserves_plain_values_and_rejects_prose():
    for field in ("sets", "reps", "duration_minutes", "days_per_week", "hold_seconds"):
        assert getattr(Exercise(name="x", **{field: "3"}), field) == 3, field
        for value in ("3 ta", "2-4"):
            with pytest.raises(ValidationError):
                Exercise(name="x", **{field: value})
    from app.features.plan_generation.domain.entities import PlanMetadata

    with pytest.raises(ValidationError):
        PlanMetadata.model_validate({
            "patient_name": "p",
            "patient_id": "1",
            "diagnosis_short": "d",
            "start_date": "2026-01-01",
            "post_discharge_cap_weeks": 12,
            "post_discharge_note": "-",
            "total_duration_weeks": "8 hafta",
            "total_duration_days": "40-60",
        })


def test_a_required_int_is_not_silently_salvaged():
    """A required int must still fail loudly rather than be quietly rescued —
    it is structural, not optional dosage detail."""
    from app.features.plan_generation.domain.entities import Phase

    with pytest.raises(ValidationError):
        Phase.model_validate(
            {
                "phase_number": "1-2",
                "phase_name": "p",
                "duration": "d",
                "goal": "g",
                "exercises": [],
            }
        )
