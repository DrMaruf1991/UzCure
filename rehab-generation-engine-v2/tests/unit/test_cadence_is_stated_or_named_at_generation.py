"""CAD: a prescription field holds a prescription; an unstated cadence is named at generation.

SYMPTOM (staging 2026-10-10, engine 61743d5; probe staging-probes/CAD): 11 of 24
delivered exercises had days_per_week null and a frequency label that is prose
about its own absence ("Weekly frequency to be confirmed", "Schedule to be
confirmed.", "Weekly frequency requires doctor confirmation"), and none was
named. Delivery refuses an unstated cadence (plan_writer CADENCE_NOT_STATED),
so the question first reached the doctor as a failed approval click.

ROOT: the generation-time dose check asked only HOW MUCH
(plan_body.undosed_exercise_paths, 22b6fb2 "HOW MUCH, not how often"); when the
cadence became nullable (22b6fb2 PL-3) and delivery started refusing it
(01be063 SPEC-X8), nothing at generation named it. The frequency label was
delivered whether or not there was a cadence to label.

INVARIANT: every delivered exercise states an amount and a weekly cadence, or
the doctor is told at generation which is missing (EXERCISE_DOSE_AWAITING_DOCTOR,
with its reason); a cadence label is delivered only beside the cadence it labels.
"""

from __future__ import annotations

from app.features.plan_generation.application.pipeline.plan_body import (
    CADENCE_LABEL_GATE,
    DOSE_REASON_NO_AMOUNT,
    DOSE_REASON_NO_AMOUNT_NO_CADENCE,
    DOSE_REASON_NO_CADENCE,
    dose_awaiting_findings,
    drop_cadence_labels,
    uncadenced_exercise_paths,
)
from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import _PubMedTransport, _ledger_schema  # noqa: F401


def _subjects(paths, plan):
    return {path: {"text": path, "source": "plan"} for path in paths}


def _plan():
    return {"phases": [
        {"exercises": [
            {"name": "a", "sets": 2, "reps": 10, "days_per_week": 5, "frequency": "5 days a week"},
            {"name": "b", "sets": 1, "reps": 5, "days_per_week": None, "frequency": "Schedule to be confirmed."},
            {"name": "c", "days_per_week": 3, "frequency": "3 days a week"},
            {"name": "d", "days_per_week": None, "frequency": "Weekly frequency to be confirmed"},
            {"name": "e", "duration_minutes": 10, "days_per_week": 0, "frequency": ""},
        ]},
    ]}


def test_an_exercise_without_a_weekly_cadence_is_found():
    assert uncadenced_exercise_paths(_plan()) == [
        "phases.0.exercises.1", "phases.0.exercises.3", "phases.0.exercises.4"]
    # A withheld exercise is not delivered and asks nothing.
    assert uncadenced_exercise_paths(_plan(), {"phases.0.exercises.1"}) == [
        "phases.0.exercises.3", "phases.0.exercises.4"]


def test_a_label_without_a_cadence_is_not_delivered():
    plan = _plan()
    emptied = drop_cadence_labels(plan)
    assert emptied == ["phases.0.exercises.1.frequency", "phases.0.exercises.3.frequency"]
    labels = [e["frequency"] for e in plan["phases"][0]["exercises"]]
    assert labels == ["5 days a week", "", "3 days a week", "", ""]


def test_each_exercise_is_named_once_with_what_it_is_missing():
    findings = dose_awaiting_findings(_plan(), set(), _subjects)
    by_reason = {f["reason"]: f["paths"] for f in findings}
    assert by_reason == {
        # b: an amount, no cadence; e: a duration, and 0 days a week is no cadence
        DOSE_REASON_NO_CADENCE: ["phases.0.exercises.1", "phases.0.exercises.4"],
        DOSE_REASON_NO_AMOUNT: ["phases.0.exercises.2"],
        DOSE_REASON_NO_AMOUNT_NO_CADENCE: ["phases.0.exercises.3"],
    }
    assert all(f["kind"] == "exercise_dose_awaiting_doctor" and f["outcome"] == "PROCEED" for f in findings)
    # The amount-only sentence is the one the pipeline always wrote.
    amount = next(f for f in findings if f["reason"] == DOSE_REASON_NO_AMOUNT)
    assert amount["detail"] == (
        "1 delivered exercise(s) state no sets, repetitions, hold time or duration; the doctor states "
        "the dose or removes the exercise before approval")


def _staging_cadence(value, req, state):
    """The author writes the staging shape: no cadence, a label about its absence."""
    exercise = value["plan"]["phases"][0]["exercises"][0]
    exercise["days_per_week"] = None
    exercise["frequency"] = "Weekly frequency to be confirmed"
    return value


def test_end_to_end_the_doctor_is_asked_at_generation_and_no_placeholder_is_delivered():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.patient_projection import patient_exercise_row
    from app.features.plan_generation.application.review_localization import review_detail

    outcome, provider, repo, state, rows = h.run("cadence", author_edit=_staging_cadence)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    delivered = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert delivered["days_per_week"] is None and delivered["frequency"] == ""
    gate = next(g for g in outcome.gates if g.get("gate") == CADENCE_LABEL_GATE)
    assert gate["paths"] == ["phases.0.exercises.0.frequency"]
    finding = next(f for f in outcome.findings if f.get("kind") == "exercise_dose_awaiting_doctor")
    assert finding["reason"] == DOSE_REASON_NO_CADENCE and finding["paths"] == ["phases.0.exercises.0"]
    for language in ("en", "ru", "uz", "uz-Cyrl"):
        row = next(r.model_dump(mode="json") for r in c4_findings(outcome.findings, language)
                   if r.code == "EXERCISE_DOSE_AWAITING_DOCTOR")
        assert row["claim_path"] == "phases.0.exercises.0" and row["reason"] == DOSE_REASON_NO_CADENCE
        assert row["detail"] == review_detail("EXERCISE_DOSE_REASON_NO_CADENCE", language)
    card = patient_exercise_row(delivered, phase_number=1, ex_index=0, exercise_id="x",
                                video_url=None, thumbnail_url=None, video_source=None)
    assert card["frequency"] == "" and card["days_per_week"] is None
    assert len(rows) == 3


def test_a_stated_cadence_keeps_its_label_and_asks_nothing():
    outcome, *_ = h.run("cadenceok")
    assert outcome.artifact is not None
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert all(e["frequency"] == "5 days a week" for e in exercises)
    assert not [f for f in outcome.findings if f.get("kind") == "exercise_dose_awaiting_doctor"
                and f.get("reason") in (DOSE_REASON_NO_CADENCE, DOSE_REASON_NO_AMOUNT_NO_CADENCE)]
    assert not [g for g in outcome.gates if g.get("gate") == CADENCE_LABEL_GATE]


def test_every_reason_reads_its_own_sentence_in_four_languages():
    from app.features.plan_generation.application.review_localization import finding_detail, review_detail

    for language in ("en", "ru", "uz", "uz-Cyrl"):
        generic = review_detail("EXERCISE_DOSE_AWAITING_DOCTOR", language)
        assert finding_detail({"code": "EXERCISE_DOSE_AWAITING_DOCTOR", "reason": DOSE_REASON_NO_AMOUNT},
                              language) == generic
        for reason in (DOSE_REASON_NO_CADENCE, DOSE_REASON_NO_AMOUNT_NO_CADENCE):
            text = finding_detail({"code": "EXERCISE_DOSE_AWAITING_DOCTOR", "reason": reason}, language)
            assert text and text != generic and text == review_detail(
                f"EXERCISE_DOSE_REASON_{reason.upper()}", language)
