"""PL-3 / PL-4: "not stated" is representable, and an undosed exercise is named.

PL-3: `days_per_week` was a required key typed `integer` in the strict author
schema, so the model could not say "the record does not state a weekly
schedule" and filled 64 of 64 live exercises with a number.

PL-4: the dose check asked whether any of eight KEYS was present, and two of
them (`frequency`, `days_per_week`) are required strict-schema keys, so no
schema-valid row could fail it. 14 live AI exercises were delivered with no
sets, reps, hold or duration and nothing named them. No provider call.
"""
from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp
from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.llm_functions import plan_tool_schema
from app.features.plan_generation.application.review_localization import review_detail
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame."
)
_AMOUNTS = ("sets", "reps", "hold_seconds", "duration_minutes")


def _exercise_schema():
    return plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"]["items"]


def test_days_per_week_can_say_not_stated():
    field = _exercise_schema()["properties"]["days_per_week"]
    assert "null" in (field["type"] if isinstance(field["type"], list) else [field["type"]])
    assert "never a guessed number" in field["description"]


def _strict_row(**values):
    """An exercise as the strict schema returns it: every key present."""
    row = {key: None for key in _exercise_schema()["properties"]}
    row.update(name="Sit to stand", frequency="daily", days_per_week=7, notes="")
    row.update(values)
    return row


def test_a_schema_valid_row_with_no_amount_is_named():
    plan = {"phases": [{"exercises": [_strict_row(), _strict_row(sets=2, reps=10)]}]}
    assert cp.undosed_exercise_paths(plan) == ["phases.0.exercises.0"]


def test_a_withheld_dose_is_not_a_delivered_amount():
    plan = {"phases": [{"exercises": [_strict_row(duration_minutes=10)]}]}
    assert cp.undosed_exercise_paths(plan, {"phases.0.exercises.0.duration_minutes"}) == [
        "phases.0.exercises.0"
    ]
    # A withheld exercise is not delivered at all, so it asks nothing.
    assert cp.undosed_exercise_paths(plan, {"phases.0.exercises.0"}) == []


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def test_the_pipeline_delivers_the_plan_and_names_the_undosed_exercise(hooks):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        for key in _AMOUNTS:
            value["plan"]["phases"][0]["exercises"][0][key] = None
        return value

    pipeline = cp.CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": author}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )
    assert outcome.disposition == "PROCEED", outcome.failure
    dose = [f for f in outcome.findings if f.get("kind") == cp.EXERCISE_DOSE_FINDING]
    assert dose and "phases.0.exercises.0" in dose[0]["paths"]
    rows = [r for r in c4_findings(outcome.findings, "en") if r.code == "EXERCISE_DOSE_AWAITING_DOCTOR"]
    assert [r.claim_path for r in rows] == ["phases.0.exercises.0"]


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_the_dose_question_is_written_in_every_language(language):
    text = review_detail("EXERCISE_DOSE_AWAITING_DOCTOR", language)
    assert text and len(set(text.split())) > 8
