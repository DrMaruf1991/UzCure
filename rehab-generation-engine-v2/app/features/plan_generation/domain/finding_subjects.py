"""What a finding is about, in words the doctor recognises (2026-09-26).

A finding names its items by path: ``facts[23].source_quote``,
``phases.0.exercises.2.sets``. A path is this system's address, not something a
doctor can read, and for layer-1 facts it is not even on the screen: the
delivered plan carries no fact list. Staging job e7df28f5 showed three
verification cards with the same headline and nothing else, one per realigned
quotation, so the doctor was asked to decide three times without being able to
tell which fact each decision was about.

So every item a finding names travels with its own text, taken when the
finding is raised, from the very object the path indexes. Later is too late:
the fact list is re-indexed when an unverifiable fact is dropped, and pruning
removes the withheld leaves from the plan.

``source`` says whose words these are, which decides how the screen tags them:
``case`` is the doctor's own case text (a fact's verbatim quotation), ``plan``
is the plan in its output language.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

SUBJECT_MAX_CHARS = 300

_FACT = re.compile(r"^facts\[(\d+)\]")


def item_key(path: str) -> str:
    """The item a path is about. A fact is one item whichever of its fields a
    check names: ``facts[37].source_quote`` (the quotation did not match) and
    ``facts[37]`` (so the fact was not admitted) are one event, decided once."""
    found = _FACT.match(path)
    return f"facts[{found.group(1)}]" if found else path


def _clip(text: Any) -> str:
    return str(text or "").strip()[:SUBJECT_MAX_CHARS]


def case_fact_subject(fact: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The words a finding names a case fact by: the doctor's own sentence
    (`source_quote`, source "case") first; the assessor's normalised `value` only
    when the fact holds no quote, and then said to be the plan's words ("plan").
    Staging 2026-10-17 (jobs bc9a11d1, 2b277bdf): three builders put the English
    `value` under source "case", so English sentences stood untagged inside Uzbek
    output (Astra F-1); uzbek_orthography keeps a "case" subject verbatim, so the
    leak was also exempt from the script check."""
    if not isinstance(fact, Mapping):
        return None
    quote = _clip(fact.get("source_quote"))
    if quote:
        return {"text": quote, "source": "case"}
    value = _clip(fact.get("value"))
    return {"text": value, "source": "plan"} if value else None


def subject_at(
    path: str,
    *,
    plan: Mapping[str, Any] | None = None,
    facts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, str] | None:
    """The text of the item at ``path``, or None when the path is a whole
    section (the screen names sections itself) or indexes nothing."""
    found = _FACT.match(path)
    if found:
        index = int(found.group(1))
        if facts is None or index >= len(facts) or not isinstance(facts[index], Mapping):
            return None
        fact = facts[index]
        # The doctor's own sentence first: it is what they wrote and can find.
        quote = _clip(fact.get("source_quote"))
        if quote:
            return {"text": quote, "source": "case"}
        value = _clip(fact.get("value"))
        return {"text": value, "source": "plan"} if value else None
    if plan is None:
        return None
    parts = [part for part in path.split(".") if part]
    if len(parts) < 2:
        return None
    # The occurrence of the plan row the path is inside, captured while the
    # path still indexes it (domain/plan_rows, roots V5 and 4.1). Captured
    # even where the item's words are blank, so the finding still names its row.
    from app.features.plan_generation.domain.plan_rows import occurrence_at

    occurrence = occurrence_at(plan, path)
    row = {"occurrence_id": occurrence} if occurrence else {}
    if len(parts) >= 4 and parts[0] == "phases" and parts[2] == "exercises":
        # Any field of an exercise is about that exercise: its name says which.
        try:
            exercise = plan["phases"][int(parts[1])]["exercises"][int(parts[3])]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
        name = _clip(exercise.get("name")) if isinstance(exercise, Mapping) else ""
        if not name:
            return {"text": "", "source": "plan", **row} if row else None
        return {"text": name, "source": "plan", **row}
    value: Any = plan
    for part in parts:
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            return {"text": "", "source": "plan", **row} if row else None
    if isinstance(value, Mapping):
        value = next(
            (value.get(key) for key in ("name", "medication", "alert", "criterion", "text", "value") if value.get(key)),
            None,
        )
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        text = _clip(value)
        if text:
            return {"text": text, "source": "plan", **row}
    return {"text": "", "source": "plan", **row} if row else None


def subjects_for(
    paths: Iterable[str],
    *,
    plan: Mapping[str, Any] | None = None,
    facts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, str]]:
    """``{path: {"text", "source"}}`` for every path that names an item."""
    out: dict[str, dict[str, str]] = {}
    for path in paths:
        subject = subject_at(str(path), plan=plan, facts=facts)
        if subject is not None:
            out[str(path)] = subject
    return out
