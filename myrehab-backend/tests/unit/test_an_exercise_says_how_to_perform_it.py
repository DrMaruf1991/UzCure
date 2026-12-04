"""Three per-exercise fields that a live screen asks for and could not receive.

THE DEFECT
----------
The exercise object in the plan-authoring tool schema is
`additionalProperties: False`. A field with no slot there is not merely
undocumented: the payload carrying it is INVALID (OpenAI strict and Gemini
enforce it at the provider), and anything that survives is discarded by
`Exercise.model_config = ConfigDict(extra="ignore")`. So a slot is the binding
constraint -- not the entity, not the prompt, not the database.

Three fields were on the wrong side of it, each with a reader already in place:

  instructions -> `plan_exercises.exercise_description`, which `today_tasks`
                  renders as the patient's movement instruction and which
                  `plan_validator._validate_exercises` checks before warning
                  NO_EXERCISE_GUIDANCE. An exercise with no video is a COMPLETE
                  prescription in this system -- education, breathing, pacing and
                  ADL items need no demonstration -- and for every one of those
                  this is the only text that could tell the patient what to do.
                  The manual composer has always written that column
                  (plan_save.py, from an `instructions` key); the generated path
                  never did.

  progression  -> the doctor review workspace's "Progress when" attribute chip
  regression   -> the same workspace's "Ease off when" chip
                  (myrehab-frontend .../uz/plan-workspace.tsx, `ATTRIBUTES`,
                  which reads `exercise[field]` by name).

WHY progression / regression ARE BACK
-------------------------------------
They were deliberately REMOVED on 2026-07-26 (#530, "drop the Guidance & safety
column and stop generating what it fed") on an explicit and correct cost rule:
they fed only a composer column that had been deleted, and an unrendered
per-exercise field is pure output spend on every generation.

That reason expired on 2026-08-23, when the frontend rebuilt plan review as a
clinical document and made both first-class chips again. Nobody reopened the
schema, so for the whole period since, two chips on the doctor's screen have
been structurally unfillable -- and because both fields were ALREADY declared on
`entities.Exercise`, they looked supported while being permanently "". The rule
that removed them is the same rule that puts them back.

`tests/features/plan_generation/infrastructure/test_output_schema.py` still
asserts their ABSENCE, quoting the 2026-07-26 rationale. That guard is doing
exactly its job -- it is a tripwire, and this is the evidence it was waiting
for. It needs an owner decision, not a quiet edit.

WHAT IS DELIBERATELY NOT HERE
-----------------------------
`purpose`, `starting_position`, `breathing_cue`, `equipment` and `stop_criteria`
are NOT added. Nothing in either application renders them and no column stores
them, so under the same 2026-07-26 rule they would be pure spend: measured, they
roughly double an exercise object in English and roughly triple it in Cyrillic,
on the `phases` segment that already dominates wall-clock. A field the model
fills that nothing reads is worse than an absent one.
"""

from __future__ import annotations

from datetime import date

import jsonschema
import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.domain.entities import Exercise, GeneratedPlan
from app.features.plan_generation.infrastructure.language_check import (
    script_mismatch_paths,
)
from app.features.plan_generation.application.llm_functions import plan_tool_schema
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

# Named once; every test ranges over this tuple so none can be quietly dropped
# from coverage.
PRESCRIPTION_FIELDS = ("instructions", "progression", "regression")

# What a model actually authoring them looks like, in the plan's own language.
AUTHORED = {
    "instructions": "Slide your heel towards your buttock, bending the knee as "
    "far as is comfortable, then slowly slide it back out.",
    "progression": "Move to seated heel slides once you reach 90 degrees",
    "regression": "Bend less far, and use a towel to help the slide",
}

# The five the audit also named, deliberately left unreachable until something
# renders them. Pinned so "we added three of eight" stays a stated decision
# rather than an oversight someone has to rediscover.
DEFERRED_FIELDS = (
    "purpose",
    "starting_position",
    "breathing_cue",
    "equipment",
    "stop_criteria",
)


def _exercise_item_schema() -> dict:
    """The wire-level contract for ONE exercise, as the provider receives it."""
    schema = plan_tool_schema()
    return schema["properties"]["phases"]["items"]["properties"]["exercises"]["items"]


def _exercise_payload(**overrides) -> dict:
    payload = {
        "name": "Supine heel slides",
        "frequency": "Twice daily",
        "days_per_week": 7,
        "notes": "Work inside a pain-free range.",
        # No `has_video`: media is server-set, never authored (plan_tool_schema).
    }
    payload.update(overrides)
    return payload


def _plan(exercise: dict) -> GeneratedPlan:
    """A minimal plan that carries exactly one exercise."""
    return GeneratedPlan.model_validate(
        {
            "verdict": "proceed",
            "plan_metadata": {
                "patient_name": "A. Patient",
                "patient_id": "P-1",
                "diagnosis_short": "Post-TKR rehabilitation",
                "start_date": date.today().isoformat(),
                "post_discharge_cap_weeks": 6,
                "post_discharge_note": "Review at six weeks.",
            },
            "phases": [
                {
                    "phase_number": 1,
                    "phase_name": "Protected mobilisation",
                    "duration": "2 weeks",
                    "goal": "Restore pain-free range",
                    "exercises": [exercise],
                }
            ],
            "diet_plan": {},
            "actions": {
                "approve_button": "Approve",
                "edit_button": "Edit",
                "reject_button": "Reject",
            },
        }
    )


# ── 1. The model must be ALLOWED to author them ──────────────────────────────


def test_the_model_may_author_them():
    """The wire contract must accept all three.

    This is the reproduction. Before the slots existed the call raised
    `ValidationError: Additional properties are not allowed ('instructions',
    'progression', 'regression' were unexpected)` -- so a model that authored
    them anyway had its whole tool call rejected.
    """
    jsonschema.validate(_exercise_payload(**AUTHORED), _exercise_item_schema())


@pytest.mark.parametrize("field", PRESCRIPTION_FIELDS)
def test_each_has_its_own_slot_rather_than_sharing_notes(field):
    """Named slots, so a reader can address one field instead of mining `notes`."""
    assert field in _exercise_item_schema()["properties"]


# ── 2. They must SURVIVE into the plan that is delivered ─────────────────────


def test_every_authored_field_survives_into_the_delivered_plan():
    """A slot the entity then discards is a slot that does not exist.

    `to_api_dict()` is the exact artifact that becomes the job's `result_json`
    (what the review workspace renders) and then `rehab_plans.ai_raw_response`,
    so this is the boundary that decides whether the model's work reaches a
    human at all.
    """
    delivered = _plan(_exercise_payload(**AUTHORED))
    exercise = delivered.to_api_dict()["phases"][0]["exercises"][0]

    lost = [f for f in PRESCRIPTION_FIELDS if exercise.get(f) != AUTHORED[f]]
    assert not lost, f"authored by the model and dropped before delivery: {lost}"


# ── 3. They must stay OPTIONAL, and cheap to decline ─────────────────────────


def test_a_plan_that_omits_them_is_still_valid():
    """Absent is a legitimate clinical state and must never force a retry."""
    minimal = _exercise_payload()
    jsonschema.validate(minimal, _exercise_item_schema())
    exercise = Exercise.model_validate(minimal)
    assert [getattr(exercise, f) for f in PRESCRIPTION_FIELDS] == ["", "", ""]


def test_not_applicable_is_expressible_as_null_not_an_invented_sentence():
    """The cost guard, and the reason the type is `["string", "null"]`.

    The OpenAI adapter rewrites EVERY property into `required`
    (`openai_provider._to_openai_strict_schema`), so on that path a key cannot be
    omitted at all. Were these plain `"string"` the model would have to invent
    three sentences for every exercise of every plan -- on the `phases` segment,
    which already dominates wall-clock, and in Cyrillic, which costs ~3x per
    sentence. Admitting `null` lets it decline in ~4 tokens, and
    `_LLMOutputModel._null_means_absent` maps that back onto the "" default.
    """
    declined = _exercise_payload(**{f: None for f in PRESCRIPTION_FIELDS})
    jsonschema.validate(declined, _exercise_item_schema())

    exercise = Exercise.model_validate(declined)
    assert [getattr(exercise, f) for f in PRESCRIPTION_FIELDS] == ["", "", ""]


def test_none_of_them_is_required_of_the_model():
    """Required-ness is what would turn a cost into an unavoidable one."""
    required = set(_exercise_item_schema()["required"])
    assert required.isdisjoint(PRESCRIPTION_FIELDS)


@pytest.mark.parametrize("field", DEFERRED_FIELDS)
def test_a_field_nothing_renders_is_not_generated(field):
    """The 2026-07-26 cost rule, still in force for the fields it still fits.

    These five were named by the same audit. Nothing in the doctor workspace or
    the patient app reads them and no column stores them, so generating them
    would add output tokens per exercise, per plan, for content no one sees.
    They belong here the moment something renders them -- and not before.
    """
    assert field not in _exercise_item_schema()["properties"]
    assert not hasattr(Exercise(name="x"), field)


# ── 4. Four-language correctness ─────────────────────────────────────────────


def test_they_are_held_to_the_plans_language_like_every_other_prose_field():
    """This text reaches the patient, so it obeys the plan's output language.

    The script gate walks the delivered plan generically rather than from a list
    of known paths, so a new prose field is covered the moment it survives into
    the plan -- and is NOT covered while the entity is still discarding it.
    English prose in an Uzbek-Cyrillic plan must be reported for each field, by
    path.
    """
    delivered = _plan(_exercise_payload(**AUTHORED)).to_api_dict()

    flagged = set(script_mismatch_paths(delivered, PlanLanguage.UZ_CYRILLIC))
    unchecked = [
        f for f in PRESCRIPTION_FIELDS if f"phases.0.exercises.0.{f}" not in flagged
    ]
    assert not unchecked, (
        "English prose in a Cyrillic plan went unnoticed in these fields, so "
        f"nothing stops the patient being handed text they cannot read: {unchecked}"
    )


def test_the_same_prescription_in_the_right_script_passes_the_gate():
    """The gate must accept correct output, not merely reject wrong output."""
    uzbek = {
        "instructions": "Товонни думба томон сирғантиринг, сўнг секин қайтаринг.",
        "progression": "Ўтирган ҳолатдаги машқга ўтинг",
        "regression": "Букиш чуқурлигини камайтиринг",
    }
    delivered = _plan(
        _exercise_payload(
            name="Товонни сирпантириш",
            frequency="Кунига икки маҳал",
            notes="Оғриқсиз доирада ишланг.",
            **uzbek,
        )
    ).to_api_dict()

    flagged = set(script_mismatch_paths(delivered, PlanLanguage.UZ_CYRILLIC))
    assert not [f for f in PRESCRIPTION_FIELDS if f"phases.0.exercises.0.{f}" in flagged]


# ── 5. The movement instruction must reach the row the patient reads ─────────


class _ApproveDB:
    """A fake session that records what the approval transaction binds.

    Only the statements `_write_sync` actually issues are answered; anything
    else raises, so this cannot drift into silently accepting a rewritten
    writer.
    """

    def __init__(self):
        self.plan_exercise_params: list[dict] = []
        self.committed = False

    class _Row:
        def __init__(self, row):
            self._row = row

        def first(self):
            return self._row

        def fetchall(self):
            return []

    class _Query:
        def __init__(self, row):
            self._row = row

        def filter(self, *a, **k):
            return self

        def first(self):
            return self._row

        def scalar(self):
            # The delivery path now asks for the patient's next version number
            # before inserting. None means "this patient has no plans yet",
            # which is what this fixture models.
            return None

    def query(self, *a, **k):
        return self._Query(({"output_language": "en"},))

    def execute(self, statement, params=None):
        sql = str(statement)
        if "pg_advisory_xact_lock" in sql:
            return self._Row(None)
        if "SELECT patient_id FROM plan_generation_jobs" in sql:
            return self._Row((77,))
        if "INSERT INTO rehab_plans" in sql:
            return self._Row((101,))
        if "INSERT INTO rehab_phases" in sql:
            return self._Row((201, 1))
        if "FROM exercise_library" in sql:
            return self._Row(None)
        if "INSERT INTO plan_exercises" in sql:
            self.plan_exercise_params.append(dict(params or {}))
            return self._Row(None)
        if "INSERT INTO plan_visibility_rules" in sql:
            return self._Row(None)
        raise AssertionError(f"unexpected statement: {sql[:120]}")

    def commit(self):
        self.committed = True

    def rollback(self):  # pragma: no cover - only on an unexpected failure
        pass


def _approve(exercise: dict) -> dict:
    db = _ApproveDB()
    SqlPlanWriter(db)._write_sync(
        job_id="job-1",
        doctor_id=5,
        clinic_id=9,
        result_json=_plan(exercise).to_api_dict(),
        approved_by_id=5,
    )
    assert db.committed
    assert len(db.plan_exercise_params) == 1
    return db.plan_exercise_params[0]


def test_the_movement_instruction_lands_on_the_patients_exercise_row():
    """`instructions` is the field with a live column already waiting.

    `today_tasks` renders the patient's exercise card from the plan_exercises
    row and reads `exercise_description` for the movement instruction. The
    manual composer has always written that column and the generated path never
    did, so an AI-authored exercise reached the patient with an empty
    instruction and also tripped `plan_validator`'s NO_EXERCISE_GUIDANCE
    warning.
    """
    bound = _approve(_exercise_payload(**AUTHORED))
    assert bound["exercise_description"] == AUTHORED["instructions"]


def test_an_exercise_with_no_instruction_writes_null_not_an_empty_string():
    """NULL is the column's "absent"; "" would read as present, blank guidance."""
    bound = _approve(_exercise_payload())
    assert bound["exercise_description"] is None


def test_the_instruction_preserves_the_complete_text_column_content():
    """The migrated TEXT column retains instructions beyond the old 2000 cap."""
    bound = _approve(_exercise_payload(instructions="x" * 5000))
    assert bound["exercise_description"] == "x" * 5000
