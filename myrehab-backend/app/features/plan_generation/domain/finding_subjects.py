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
    if len(parts) >= 4 and parts[0] == "phases" and parts[2] == "exercises":
        # Any field of an exercise is about that exercise: its name says which.
        try:
            exercise = plan["phases"][int(parts[1])]["exercises"][int(parts[3])]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
        name = _clip(exercise.get("name")) if isinstance(exercise, Mapping) else ""
        return {"text": name, "source": "plan"} if name else None
    value: Any = plan
    for part in parts:
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
    if isinstance(value, Mapping):
        value = next(
            (value.get(key) for key in ("name", "medication", "alert", "criterion", "text", "value") if value.get(key)),
            None,
        )
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        text = _clip(value)
        return {"text": text, "source": "plan"} if text else None
    return None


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
