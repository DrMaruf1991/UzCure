"""Goals a doctor writes on the review screen reach the views of the approved plan (2026-09-26).

The review screen stores plan-level goals in the plan (`goals`); approval keeps
them in the approved plan's JSON. The doctor's plan details (Patient 360) and
the patient's plan read goals from the `short_term_goals` / `long_term_goals`
columns and, when those are empty, derive them from the phases, so a goal the
doctor wrote was kept but never shown after approval.

One rule, used by both: the doctor's primary and functional goals are the
long-term goals; measurable outcomes are the short-term goals (the first
phase's goal when the doctor stated none). With no doctor goals the phase
derivation is exactly what it was.
"""

from __future__ import annotations

from app.features.plan_generation.domain.plan_goals import projected_goals

PHASES = [{"goal": "Stand safely"}, {"goal": "Walk 100 m"}, {"goal": "Climb stairs"}]


def test_without_doctor_goals_the_phase_derivation_is_unchanged():
    assert projected_goals({"phases": PHASES}) == (["Stand safely"], ["Walk 100 m", "Climb stairs"])


def test_doctor_goals_are_the_goals():
    raw = {
        "phases": PHASES,
        "goals": [
            {"text": "Walk outdoors without a cane", "kind": "primary", "measure": ""},
            {"text": "Dress independently", "kind": "functional", "measure": "Barthel dressing 10/10"},
            {"text": "10-metre walk at 0.8 m/s", "kind": "outcome", "measure": "10MWT"},
        ],
    }
    short, long_ = projected_goals(raw)
    assert long_ == ["Walk outdoors without a cane", "Dress independently (Barthel dressing 10/10)"]
    assert short == ["10-metre walk at 0.8 m/s (10MWT)"]


def test_doctor_goals_without_an_outcome_keep_the_first_phase_goal_short_term():
    raw = {"phases": PHASES, "goals": [{"text": "Walk outdoors without a cane", "kind": "primary"}]}
    assert projected_goals(raw) == (["Stand safely"], ["Walk outdoors without a cane"])


def test_malformed_goals_are_ignored_not_fatal():
    assert projected_goals({"phases": PHASES, "goals": "not a list"}) == (["Stand safely"], ["Walk 100 m", "Climb stairs"])
    assert projected_goals({"goals": [None, 3, {"kind": "primary"}]}) == ([], [])


def test_both_views_use_the_rule():
    from pathlib import Path

    for path in ("app/api/endpoints/plan_save.py", "app/api/endpoints/plans.py"):
        source = Path(path).read_text(encoding="utf-8")
        assert "projected_goals(" in source, path
