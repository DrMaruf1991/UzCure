"""The approved plan's goals, as its views show them (2026-09-26).

A plan carries goals in two places: the doctor's own plan-level goals (`goals`,
written on the review screen) and each phase's goal. The doctor's plan details
(Patient 360) and the patient's plan show short- and long-term goals; this is
the one rule both use when the plan row's goal columns are empty.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _goal_text(goal: Mapping[str, Any]) -> str:
    text = str(goal.get("text") or "").strip()
    measure = str(goal.get("measure") or "").strip()
    return f"{text} ({measure})" if text and measure else text


def projected_goals(raw: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """(short_term, long_term) goal texts from the approved plan's JSON.

    The doctor's primary and functional goals are long-term; measurable
    outcomes are short-term, or the first phase's goal when none is stated.
    With no doctor goals, the first phase's goal is short-term and the rest are
    long-term, as the views derived them before.
    """
    phases = raw.get("phases") if isinstance(raw.get("phases"), list) else []
    phase_goals = [
        str(phase.get("goal") or phase.get("clinical_goals") or "").strip()
        for phase in phases
        if isinstance(phase, Mapping)
    ]
    phase_goals = [goal for goal in phase_goals if goal]
    authored = [goal for goal in (raw.get("goals") if isinstance(raw.get("goals"), list) else []) if isinstance(goal, Mapping)]
    authored = [goal for goal in authored if _goal_text(goal)]
    if not authored:
        return phase_goals[:1], phase_goals[1:]
    long_term = [_goal_text(goal) for goal in authored if str(goal.get("kind") or "primary") in ("primary", "functional")]
    short_term = [_goal_text(goal) for goal in authored if str(goal.get("kind") or "") == "outcome"]
    return (short_term or phase_goals[:1]), long_term
