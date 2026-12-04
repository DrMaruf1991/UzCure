"""The doctor and the patient must read the same dose.

`GET /plans/{id}/full` returned two representations of the same exercises in one
response:

  * a flat `exercises` list, queried LIVE from `plan_exercises`;
  * `phases[].exercises`, projected from the FROZEN `ai_raw_response` blob.

`ai_raw_response` is the generation artifact — written once at authoring time
and never rewritten. `plan_exercises` is the prescription the doctor edits and
the patient's daily tasks are built from. So after any post-delivery edit the
endpoint served the old dose and the new dose simultaneously: the patient was
already performing the new one while the doctor's own review screen still showed
the old.

The live row now owns every field it carries. The blob keeps only what the row
does not have — the evidence citation and contraindications.
"""

from __future__ import annotations

import pathlib
import re

_SRC = (
    pathlib.Path(__file__).resolve().parents[2]
    / "app" / "api" / "endpoints" / "plan_save.py"
).read_text(encoding="utf-8")


def test_an_identity_index_over_the_live_rows_exists():
    assert "_live_by_identity" in _SRC, (
        "the phase projection needs the live prescription rows to read the dose from"
    )


def test_identity_falls_back_to_name_for_an_invented_exercise():
    """An invented exercise has no registry id; its name is its only identity."""
    block = re.search(r"_live_by_identity: dict(.*?)\n\n", _SRC, re.S)
    assert block, "index construction not found"
    body = block.group(1)
    assert "exercise_id" in body and "casefold()" in body


def test_the_dose_fields_prefer_the_live_row():
    """sets/reps/hold/frequency are what the doctor last set, not what was authored."""
    for field, attr in (
        ('"sets":', 'getattr(live, "sets", None)'),
        ('"reps":', 'getattr(live, "reps", None)'),
        ('"hold_time":', 'getattr(live, "hold_seconds", None)'),
        ('"frequency_per_day":', 'getattr(live, "frequency", None)'),
    ):
        idx = _SRC.find(field)
        assert idx != -1, f"{field} not found"
        window = _SRC[idx : idx + 220]
        assert attr in window, (
            f"{field} must read the live row first; reading the frozen blob is "
            "what let the doctor and the patient see different doses"
        )


def test_the_blob_still_supplies_what_the_row_does_not_carry():
    """Not a wholesale replacement: evidence provenance lives only in the blob."""
    idx = _SRC.find('"evidence_source": ex.get("evidence_source")')
    assert idx != -1, (
        "the registry citation and contraindications have no column on "
        "plan_exercises and must still come from the generation artifact"
    )
