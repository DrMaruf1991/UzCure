"""\"The canonical exercise\" has to name one row, and for 7% of the registry it does not.

§7 already proves the mechanics around this: registry search is fast, only
relevant candidates are offered, the whole registry is never handed to the
model, ids that come back are valid, and nothing is force-matched. What none of
that answers is whether the exercise a plan names is the RIGHT row — and part of
that question is not clinical at all. Before a clinician can adjudicate the
choice, the choice has to be well posed.

Measured across the 1,473-row import: every ExerciseID is unique, which is the
identity that matters for storage. English names are not. Forty-five names are
carried by more than one row, 101 rows in all, and specialty does not rescue it:
fourteen of those groups sit entirely inside ONE specialty, so a clinician
reading "Single Leg Balance" in an MSK plan cannot tell which of three rows was
prescribed.

The consequence is clinical rather than cosmetic. Twenty-seven of the forty-five
groups DISAGREE ABOUT SAFETY — Perturbation Training is `moderate` under msk and
`high` under neuro; Inspiratory Muscle Training is `moderate` under neuro and
`low` under pulmonary; Tandem Walking is `moderate` for ataxia and `low` for a
geriatric faller. Twenty-four disagree about evidence level. Picking a different
row with the same name changes the safety envelope attached to the prescription.

Some of this is deliberate and good: the same movement genuinely carries
different dosing and different evidence in different specialties. That argues for
distinct rows, and the registry has them. It argues equally that the NAME is then
the wrong handle to reach them by, which is what these tests pin.
"""

from __future__ import annotations

import collections
import csv
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REGISTRY = REPO / "data" / "registry-import" / "exercise_registry_1473.csv"


def _rows():
    with REGISTRY.open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _by_name(rows, field="NameEN"):
    groups = collections.defaultdict(list)
    for row in rows:
        groups[_norm(row[field])].append(row)
    return {name: rs for name, rs in groups.items() if len(rs) > 1}


def test_the_registry_is_the_one_being_measured():
    """Premise guard: the numbers below mean nothing against a different file."""
    rows = _rows()
    assert len(rows) == 1473, f"the registry is now {len(rows)} rows; re-derive these measurements"
    assert {"ExerciseID", "CanonicalName", "NameEN", "Specialty", "SafetyLevel", "EvidenceLevel"} <= set(
        rows[0]
    )


def test_every_exercise_id_is_unique():
    """The identity that DOES hold, and the reason §7[5] can pass.

    Ids are unique across all 1,473 rows, so a plan that carries an id names
    exactly one exercise. Everything below is about what happens when something
    other than the id is used to identify one.
    """
    rows = _rows()
    ids = [r["ExerciseID"] for r in rows]
    assert len(set(ids)) == len(ids)


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT: 45 English names are carried by more than one row (101 rows), and "
    "14 of those groups sit inside a single specialty, so the name does not identify "
    "an exercise even with the specialty known",
)
def test_an_english_name_identifies_one_exercise():
    rows = _rows()
    duplicated = _by_name(rows)
    same_specialty = {
        name: rs for name, rs in duplicated.items() if len({r["Specialty"] for r in rs}) == 1
    }
    assert duplicated == {}, (
        f"{len(duplicated)} names cover {sum(len(v) for v in duplicated.values())} rows; "
        f"{len(same_specialty)} of them within one specialty: {sorted(same_specialty)[:10]}"
    )


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT: 27 of the duplicated names disagree about SafetyLevel, so which row "
    "is chosen changes the safety envelope attached to the prescription",
)
def test_two_rows_with_one_name_agree_about_how_safe_it_is():
    """The clinically material half.

    A name that maps to two rows is a nuisance. A name that maps to two rows
    with different safety levels is a prescription whose caution depends on
    which of them the pipeline happened to reach.
    """
    rows = _rows()
    conflicting = {
        name: sorted({(r["ExerciseID"], r["Specialty"], r["SafetyLevel"]) for r in rs})
        for name, rs in _by_name(rows).items()
        if len({r["SafetyLevel"] for r in rs}) > 1
    }
    assert conflicting == {}, (
        f"{len(conflicting)} names carry conflicting safety levels, e.g. "
        + repr(dict(list(conflicting.items())[:3]))
    )
