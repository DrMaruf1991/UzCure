"""Whether the registry RECORDED a safety field, carried apart from what it recorded.

A data contract, not a clinical rule. `exercise_library.contraindications` and
`.precautions` are JSON lists that may be NULL. Three states are different facts:

  recorded       the row lists values;
  recorded_none  the row stores an explicit empty list (the row is an approved,
                 reviewed registry row: only those are offered, v1157);
  not_recorded   the column is NULL, or its list holds nothing but null, blank or
                 the text "None" -- Python's spelling of null, written into 99 seed
                 entries and stored on 100 staging rows (audit 2026-10-06). Nothing
                 about those entries records a review, so the placeholder is not a
                 recorded "none". The same holds for the placeholder followed by one
                 parenthetical, "None (adapt to ability)" (21 staging rows, 2026-10-06):
                 a shape test on the null spelling, never on the words inside.

Unknown is never "none": the mapping used to turn NULL into [] (and a null
element into the text "None"), so the author and the verifier could not tell a row
nobody filled in from a row that lists nothing, and the placeholder reached them
as a stated fact. Which words a contraindication contains is never inspected.
"""

from __future__ import annotations

import re
from typing import Any

RECORDED = "recorded"
RECORDED_NONE = "recorded_none"
RECORDED_SOURCE_UNREVIEWED = "recorded_source_unreviewed"
NOT_RECORDED = "not_recorded"

# The registry's safety fields whose recording state reaches the model and the doctor.
SAFETY_METADATA_FIELDS: tuple[str, ...] = ("contraindications", "precautions")

# How a null reaches a text column through Python's str(), alone or followed by
# one parenthetical; a shape, not a clinical word. The parenthetical's words are
# never read (v1186 moves them, verbatim, to precautions).
_NULL_PLACEHOLDER = re.compile(r"None(?:\s*\([^()]*\))?")


def is_placeholder(text: str) -> bool:
    """Whether a stored list element is the null placeholder, not a value."""
    return _NULL_PLACEHOLDER.fullmatch(str(text).strip()) is not None


def recorded_entries(stored: Any) -> list[str] | None:
    """The values a stored list records, or None when the field is not recorded.

    An explicit empty list stays []. Null elements, blank strings and the null
    placeholder ("None", or "None (...)") are not values; a list holding only
    those is not recorded.
    """
    if not isinstance(stored, (list, tuple)):
        return None
    entries = [
        text
        for item in stored
        if item is not None
        for text in [str(item).strip()]
        if text and not is_placeholder(text)
    ]
    if entries or len(stored) == 0:
        return entries
    return None


def recording_state(entries: list[str] | None) -> str:
    """The state of a field as `recorded_entries` returned it."""
    if entries is None:
        return NOT_RECORDED
    return RECORDED if entries else RECORDED_NONE


def safety_metadata(row: Any) -> dict[str, tuple[str, list[str]]]:
    """{field: (state, recorded values)} for each registry safety field of an offered row.

    Re-reads the field through `recorded_entries` (idempotent), so a row built
    anywhere other than the repository mapping -- a checkpoint replay, a test
    double -- is judged by the same contract. A value that still equals the
    pinned unreviewed primary-source enrichment packet carries
    `recorded_source_unreviewed` rather than `recorded`.
    """
    from app.services.registry_source_enrichment import is_source_enrichment_value

    exercise_id = getattr(row, "exercise_id", None)
    out: dict[str, tuple[str, list[str]]] = {}
    for field in SAFETY_METADATA_FIELDS:
        entries = recorded_entries(getattr(row, field, None))
        state = recording_state(entries)
        if state == RECORDED and is_source_enrichment_value(exercise_id, field, entries):
            state = RECORDED_SOURCE_UNREVIEWED
        out[field] = (state, list(entries or []))
    return out


def safety_metadata_recording(row: Any) -> dict[str, str]:
    """{field: state} for each registry safety field of an offered row."""
    return {field: state for field, (state, _) in safety_metadata(row).items()}
