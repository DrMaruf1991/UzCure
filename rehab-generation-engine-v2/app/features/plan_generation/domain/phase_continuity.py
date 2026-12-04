"""ONE EXERCISE ACROSS PHASES: a continuation, never an unexplained copy (root 4.4, UI-R8).

Staging tka 8b29f360 delivered "Gait Training With an Assistive Device" in phases 1, 2
and 3 byte-identical (sets, reps, days, progression); ards 100cedf4 repeated one gait
exercise three times, differing only in its notes. Nothing in the plan said these rows
were one exercise, and nothing checked that a repeated row changed, so the doctor read
three unrelated cards and the patient three identical prescriptions.

The contract (exactly three calls):

    AUTHOR  the same exercise in a later phase is a continuation: it states in
            `change_from_previous_phase` what changes (dose, intensity, support) or
            the patient-specific reason it deliberately stays the same;
    server  links each continuation to the occurrence it continues
            (`continues_occurrence`: the latest earlier occurrence of the same
            exercise), so every reader can show one exercise progressing;
    VERIFY  refuses an unchanged continuation with no stated reason
            (PHASE_REPEAT_WITHOUT_PROGRESSION); one it let through still reaches the
            doctor as that finding (`unexplained_repeats`).

"The same exercise" is machine identity: the registry id, or, for an exercise
without one, its own name compared whole. "Unchanged" is equality of every authored
field but the name, the notes and the continuation statement. No clinical text is
interpreted.
"""

from __future__ import annotations

from typing import Any, Iterator, Mapping

from app.features.plan_generation.domain.plan_rows import FIELD

LINK = "continues_occurrence"
CHANGE = "change_from_previous_phase"
CODE = "PHASE_REPEAT_WITHOUT_PROGRESSION"
# Fields that are not the prescription: identity, the words a card is titled and
# annotated with, the continuation statement and every server-owned field.
_NOT_PRESCRIPTION = frozenset({
    "name", "notes", CHANGE, FIELD, LINK, "has_video", "video_url", "media_state", "origin",
    "evidence_source", "evidence_level", "registry_provenance", "ai_suggested", "dose_applicability",
})


def _identity(exercise: Mapping[str, Any]) -> str:
    identifier = str(exercise.get("exercise_id") or "").strip()
    if identifier:
        return f"id:{identifier}"
    name = " ".join(str(exercise.get("name") or "").split()).casefold()
    return f"name:{name}" if name else ""


def _exercises(plan: Any) -> Iterator[tuple[int, int, dict]]:
    phases = plan.get("phases") if isinstance(plan, Mapping) else None
    for p, phase in enumerate(phases or []):
        if isinstance(phase, Mapping):
            for e, exercise in enumerate(phase.get("exercises") or []):
                if isinstance(exercise, dict):
                    yield p, e, exercise


def continuations(plan: Any) -> list[tuple[str, str, dict, dict]]:
    """(path, continued path, row, continued row) for every exercise that continues an
    earlier phase's occurrence of the same exercise (the latest one)."""
    latest: dict[str, tuple[int, str, dict]] = {}
    out = []
    for p, e, exercise in _exercises(plan):
        key = _identity(exercise)
        if not key:
            continue
        earlier = latest.get(key)
        path = f"phases.{p}.exercises.{e}"
        if earlier is not None and earlier[0] < p:
            out.append((path, earlier[1], exercise, earlier[2]))
        latest[key] = (p, path, exercise)
    return out


def link_continuations(plan: Any) -> None:
    """Set `continues_occurrence` on every continuation (in place; rows stamped first)."""
    for _path, _before, row, earlier in continuations(plan):
        if earlier.get(FIELD) and not row.get(LINK):
            row[LINK] = earlier[FIELD]


def _prescription(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in _NOT_PRESCRIPTION}


def unexplained_repeats(plan: Any, withheld: Any = ()) -> list[str]:
    """Delivered continuations whose prescription is unchanged and that state no change or reason."""
    removed = {str(path) for path in withheld or ()}
    return [
        path for path, _before, row, earlier in continuations(plan)
        if path not in removed
        and not str(row.get(CHANGE) or "").strip()
        and _prescription(row) == _prescription(earlier)
    ]


def repeat_findings(plan: Any, withheld: Any, verdicts: Any, subjects_for: Any) -> list[dict[str, Any]]:
    """The doctor's finding for each unexplained repeat VERIFY did not refuse (fail closed:
    a contract breach the verifier let through is never silent)."""
    refused = {
        str(row.get("claim_path") or "")
        for row in verdicts or ()
        if isinstance(row, Mapping) and str(row.get("verdict") or "") not in ("", "SUPPORTED")
    }
    paths = [path for path in unexplained_repeats(plan, withheld) if path not in refused]
    if not paths:
        return []
    return [{
        "kind": CODE.lower(),
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"{len(paths)} exercise(s) repeat an earlier phase's prescription unchanged and state no "
            "progression or reason; state what changes in this phase, or remove the repeat"
        ),
        "paths": paths,
        "subjects": subjects_for(paths, plan=plan),
    }]
