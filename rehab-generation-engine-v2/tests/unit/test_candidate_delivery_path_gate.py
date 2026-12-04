"""What has to be true before a three-layer plan reaches a patient.

The three layers already produce a real `GeneratedPlan`, so approval and
persistence worked unchanged. Delivery did not: `_mark_delivered_sync` published
on `status = 'approved'` and doctor ownership alone, so nothing that reached the
patient was ever compared against the artifact a doctor had actually said yes
to. `candidate_delivery.may_deliver` already decides that question and was never
asked.

These tests drive the two halves of the fix through `SqlPlanWriter` itself —
`_record_delivery_approval` at approve and `_refuse_undelivered_candidate` at
deliver — against a session double, so the rules are exercised rather than the
database. Every refusal below is `may_deliver`'s own; none of them is
re-implemented in the writer.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.infrastructure.plan_writer import (
    DELIVERY_APPROVAL_KEY,
    SqlPlanWriter,
    candidate_safety_block,
    media_confirmations_from_plan,
)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _Db:
    """Only what the two methods under test call: `execute`.

    Phase and exercise rows are returned by table name so a test can change what
    the database "now holds" between approve and deliver, which is the whole
    point of recomputing the signature at delivery.
    """

    def __init__(self, phases, exercises):
        self.phases = phases
        self.exercises = exercises
        self.updates: list[dict] = []

    def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM rehab_phases" in sql:
            return _Result(self.phases)
        if "FROM plan_exercises" in sql:
            return _Result(self.exercises)
        if "UPDATE rehab_plans" in sql:
            self.updates.append(dict(params or {}))
            return _Result([])
        raise AssertionError(f"unexpected statement: {sql}")


# (phase_number, phase_name, expected_duration_days, entry, exit, regression)
_PHASE_ROWS = [(1, "early", 14, None, "pain <3/10", "effusion returns")]
# (phase_number, name, exercise_id, sets, reps, duration_minutes, hold_seconds,
#  stop_if_pain_exceeds, frequency, days_per_week, video_url, video_source,
#  description, precautions, contraindications)
_EXERCISE_ROWS = [
    (1, "heel slide", "EX-1", 3, 10, None, None, 5, "daily", 7, None, None, "slide", None, None),
    (1, "quad set", "", 3, 12, None, None, 5, "daily", 7, None, None, "squeeze", None, None),
]

def _result_json(*, bindings, video_urls=()):
    """A persisted candidate job result: plan body plus `__meta.safety`."""
    exercises = [
        {"name": "heel slide", "sets": 3, "reps": 10},
        {"name": "quad set", "sets": 3, "reps": 12},
    ]
    for index, url in enumerate(video_urls):
        if url:
            exercises[index]["video_url"] = url
    return {
        "verdict": "proceed",
        "phases": [{"phase_number": 1, "phase_name": "early", "exercises": exercises}],
        "__meta": {
            "safety": {
                "pipeline": "three-layer",
                "artifact_signature": "a" * 64,
                "policy_version": "policy/1",
                "policy_hash": "b" * 64,
                "media_bindings": list(bindings),
            }
        },
    }


_BOUND = [
    {"claim_path": "phases.0.exercises.0", "media_state": "BOUND", "video": "https://v/1"},
    {"claim_path": "phases.0.exercises.1", "media_state": "NOT_REQUIRED", "video": None},
]
_ASKS = [
    {"claim_path": "phases.0.exercises.0", "media_state": "BOUND", "video": "https://v/1"},
    {"claim_path": "phases.0.exercises.1", "media_state": "DOCTOR_MAY_ADD", "video": None},
]


def _approve(db, result_json, *, patient_id=77, clinic_id=3, doctor_id=9):
    from datetime import datetime, timezone

    writer = SqlPlanWriter(db)
    writer._record_delivery_approval(
        plan_id=41,
        patient_id=patient_id,
        clinic_id=clinic_id,
        doctor_id=doctor_id,
        approved_at=datetime(2026, 9, 4, 10, 0, tzinfo=timezone.utc),
        result_json=result_json,
        candidate=candidate_safety_block(result_json),
    )
    return json.loads(db.updates[-1]["raw"])


def _deliver(db, ai_raw, *, patient_id=77, clinic_id=3):
    SqlPlanWriter(db)._refuse_undelivered_candidate(
        plan_id=41, patient_id=patient_id, clinic_id=clinic_id, ai_raw=ai_raw
    )


def test_the_approval_names_the_artifact_the_patient_will_receive():
    """An 'approved' flag is not an approval OF anything.

    Before this, the only thing carried past approve was `status='approved'`, so
    delivery had nothing to compare the published plan against.
    """
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_BOUND))
    block = stored[DELIVERY_APPROVAL_KEY]

    assert block["content_signature"].startswith("hs256v1:")  # keyed (audit R8)
    assert len(block["content_signature"]) == len("hs256v1:") + 64
    assert block["subject"] == {"patient_id": 77, "clinic_id": 3}
    assert block["approved_by"] == 9
    assert block["approved_at"].startswith("2026-09-04T10:00")
    # The pipeline's own signature is recorded as provenance. This result carries
    # no persisted artifact (a job from before §8.3), so the echoed value is it;
    # test_the_signed_artifact_is_persisted_once covers the recomputed one.
    assert block["pipeline_artifact_signature"] == "a" * 64
    assert block["policy_version"] == "policy/1"


def test_an_incumbent_plan_is_not_gated():
    """This must not retroactively make every existing plan undeliverable."""
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    incumbent = {"verdict": "proceed", "__meta": {"safety": {"red_flags": []}}}
    assert candidate_safety_block(incumbent) is None
    _deliver(db, incumbent)  # returns silently
    assert db.updates == []


def test_an_unchanged_plan_is_delivered():
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_BOUND))
    _deliver(db, stored)  # no refusal


def test_a_dose_changed_after_approval_is_not_the_approved_plan():
    """THE RECOMPUTE IS REAL.

    The signature is re-derived at delivery from the rows the patient will be
    served from, so a change to the persisted prescription after approval is a
    different artifact and the approval stops applying to it.
    """
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_BOUND))

    changed = list(_EXERCISE_ROWS)
    changed[0] = (1, "heel slide", "EX-1", 3, 300, None, None, 5, "daily", 7, None, None, "slide", None, None)
    db.exercises = changed

    with pytest.raises(ValueError) as exc:
        _deliver(db, stored)
    assert "does not match its own signature" in str(exc.value)


def test_a_phase_gate_changed_after_approval_is_caught():
    """Progression and regression criteria are part of what was approved.

    `phase_progression` reads both to decide whether a patient advances or is
    stepped back, so silently rewriting one changes the clinical plan.
    """
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_BOUND))
    db.phases = [(1, "early", 14, None, "pain <9/10", "effusion returns")]

    with pytest.raises(ValueError) as exc:
        _deliver(db, stored)
    assert "does not match its own signature" in str(exc.value)


def test_an_approval_cannot_be_carried_to_another_patient():
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_BOUND))

    with pytest.raises(ValueError) as exc:
        _deliver(db, stored, patient_id=78)
    assert "authored for a different patient" in str(exc.value)


def test_an_unanswered_media_question_never_stops_the_delivery():
    """RG-5, OM-72, F18, HX L-30 (decided): a media question never blocks.

    It refused the delivery until answered (76/76 questions on the staging
    milestone, 0/959 registry videos content-reviewed). Approval closes it as
    approved without a video; the exercise is delivered with none.
    """
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_ASKS))
    assert stored[DELIVERY_APPROVAL_KEY]["media_confirmations"] == {}
    _deliver(db, stored)  # no refusal


def _confirm(result: dict, path: str, asset_id: str) -> dict:
    """The record media_routes' confirm writes: this asset, this URL, this exercise."""
    from app.features.plan_generation.application.media_binding import (
        exercise_at,
        exercise_fingerprint,
    )

    exercise = exercise_at(result, path)
    result["__meta"].setdefault("confirmed_media", {})[path] = {
        "asset_id": asset_id,
        "url": exercise["video_url"],
        "exercise_fingerprint": exercise_fingerprint(exercise),
    }
    return result


def test_a_doctor_confirmed_video_answers_the_question():
    """The answer is the asset the doctor confirmed (HX CC, D-21), never the URL."""
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    result = _result_json(bindings=_ASKS, video_urls=("", "https://clinic.example/quad.mp4"))
    stored = _approve(db, _confirm(result, "phases.0.exercises.1", "asset-7"))
    assert stored[DELIVERY_APPROVAL_KEY]["media_confirmations"] == {
        "phases.0.exercises.1": "confirmed-asset:asset-7"
    }
    _deliver(db, stored)  # no refusal


def test_every_reason_is_reported_not_the_first():
    """A doctor fixing one refusal should not have to ask again for the next."""
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _approve(db, _result_json(bindings=_ASKS))
    db.phases = [(1, "early", 14, None, "pain <9/10", "effusion returns")]

    with pytest.raises(ValueError) as exc:
        _deliver(db, stored, patient_id=78)
    message = str(exc.value)
    assert "does not match its own signature" in message
    assert "authored for a different patient" in message
    # An unanswered media question is no longer a reason (RG-5).
    assert "phases.0.exercises.1" not in message


def test_a_media_answer_is_read_from_the_plan_the_doctor_approved():
    """The path arithmetic is positional, exactly as `bind_media` indexed it."""
    result = _result_json(bindings=_ASKS, video_urls=("", "https://v/2"))
    # An address nobody confirmed is no answer (D-21).
    assert media_confirmations_from_plan(result, _ASKS) == {}
    _confirm(result, "phases.0.exercises.1", "asset-2")
    assert media_confirmations_from_plan(result, _ASKS) == {
        "phases.0.exercises.1": "confirmed-asset:asset-2"
    }
    # A binding that needs nothing is never turned into a confirmation — a
    # confirmation for a path nobody asked about is itself a refusal reason.
    assert media_confirmations_from_plan(result, _BOUND) == {}
