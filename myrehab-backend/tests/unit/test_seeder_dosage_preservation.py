"""Seeder emits a CONSUMABLE dose envelope (cardiac aerobic fix).

Root defect: db_seeder wrote the registry's RAW dose keys (duration_seconds /
duration_minutes) into `dosage_ranges`. No consumer reads those keys, so a
duration-based exercise was not recognized as such: when the LLM omitted its
dose the safety-check's "synthesize a duration" net never fired and the exercise
reached the patient with no sets, reps OR duration. These tests prove the seeder
now ALSO emits the normalized envelope (non-rep sentinel + duration_min, derived
from the registry's own value) the dose-clamp/synthesis actually reads — and,
end-to-end, that a dose is now synthesized instead of left empty.
"""

from __future__ import annotations

from app.models.exercise_library import ExerciseLibrary
from app.services.db_seeder import (
    _dosage_ranges_from_entry,
    _dose_backfill_value,
    reconcile_exercise_dose,
)


def test_cardiac_aerobic_dose_preserved():
    # Real shape from cardiac_registry.py (duration-based, no sets/reps).
    ex = {
        "default_dosage": {
            "duration_seconds": 90,
            "tempo": "moderate",
            "frequency": "every_session",
        },
        "hr_response": "low",
    }
    dr = _dosage_ranges_from_entry(ex)
    # Raw keys preserved for display.
    assert dr["duration_seconds"] == 90
    assert dr["tempo"] == "moderate"
    assert dr["frequency"] == "every_session"
    assert dr["hr_response"] == "low"  # top-level sibling also kept
    # AND the normalized envelope the dose-clamp/synthesis consumer reads is added,
    # derived from the registry's own value: non-rep sentinel + duration floor
    # (90s -> 2 min). Without this the exercise reaches the patient dose-less.
    assert dr["reps_min"] == 1 and dr["reps_max"] == 1  # non-rep sentinel
    assert dr["duration_min"] == 2  # round(90/60)
    assert "duration_max" not in dr  # no invented upper cap (progression allowed)


def test_duration_minutes_entry_normalized_directly():
    # Longer aerobic conditioning uses duration_minutes (already minutes).
    ex = {"default_dosage": {"duration_minutes": 10, "frequency": "3-5x weekly"}}
    dr = _dosage_ranges_from_entry(ex)
    assert dr["reps_min"] == 1 and dr["reps_max"] == 1
    assert dr["duration_min"] == 10


def test_sub_minute_duration_floors_to_one_minute():
    ex = {"default_dosage": {"duration_seconds": 30, "frequency": "every_session"}}
    dr = _dosage_ranges_from_entry(ex)
    assert dr["duration_min"] == 1  # max(1, round(30/60))


def test_rep_based_not_marked_non_rep():
    # A rep-based exercise must NOT get the non-rep sentinel — it stays rep-based
    # (its dose lives in the flat default_sets/default_reps columns).
    ex = {"default_dosage": {"sets": 2, "reps": 10, "hold_seconds": 5}}
    dr = _dosage_ranges_from_entry(ex)
    assert dr.get("reps_min") != 1  # no sentinel
    assert "duration_min" not in dr


def test_rep_based_dose_preserved():
    ex = {"default_dosage": {"sets": 2, "reps": 10, "hold_seconds": 5, "frequency": "2x daily"}}
    dr = _dosage_ranges_from_entry(ex)
    assert dr["sets"] == 2 and dr["reps"] == 10
    assert dr["hold_seconds"] == 5 and dr["frequency"] == "2x daily"


def test_explicit_dosage_ranges_take_precedence():
    ex = {
        "dosage_ranges": {"reps_min": 5, "reps_max": 15, "reps": 12},
        "default_dosage": {"reps": 99},  # must NOT overwrite the explicit range's reps
    }
    dr = _dosage_ranges_from_entry(ex)
    assert dr["reps"] == 12
    assert dr["reps_min"] == 5 and dr["reps_max"] == 15


def test_no_dose_returns_none():
    assert _dosage_ranges_from_entry({"canonical_name": "x"}) is None
    assert _dosage_ranges_from_entry({}) is None


def test_hr_response_without_default_dosage():
    dr = _dosage_ranges_from_entry({"hr_response": "minimal"})
    assert dr == {"hr_response": "minimal"}


# ── reconciliation backfill decision (tidy-up job) ──────────────────────────

_CARDIAC = {
    "default_dosage": {"duration_seconds": 90, "tempo": "moderate"},
    "hr_response": "low",
}


def test_backfill_adds_missing_cardiac_dose_to_empty_row():
    # A row seeded before the fix has no dosage_ranges → backfill fills it with
    # BOTH the raw display keys and the normalized consumer envelope.
    new = _dose_backfill_value(None, _CARDIAC)
    assert new == {
        "duration_seconds": 90,
        "tempo": "moderate",
        "hr_response": "low",
        "reps_min": 1,
        "reps_max": 1,
        "duration_min": 2,
    }


def test_backfill_upgrades_raw_only_row_with_normalized_keys():
    # A row seeded by the OLD raw-only code (no normalized keys) is reconciled:
    # the backfill adds the consumer envelope so its cardiac dose becomes usable.
    raw_only = {"duration_seconds": 90, "tempo": "moderate", "hr_response": "low"}
    new = _dose_backfill_value(raw_only, _CARDIAC)
    assert new is not None
    assert new["reps_min"] == 1 and new["reps_max"] == 1 and new["duration_min"] == 2
    # curated raw values untouched
    assert new["tempo"] == "moderate"


def test_backfill_is_idempotent_when_fully_normalized():
    # An already-normalized row → no update (returns None) so re-running is a no-op.
    existing = {
        "duration_seconds": 90,
        "tempo": "moderate",
        "hr_response": "low",
        "reps_min": 1,
        "reps_max": 1,
        "duration_min": 2,
    }
    assert _dose_backfill_value(existing, _CARDIAC) is None


def test_backfill_never_overwrites_curated_values():
    existing = {"tempo": "slow"}  # a curated value the row already has
    new = _dose_backfill_value(existing, _CARDIAC)
    assert new["tempo"] == "slow"  # preserved, not overwritten
    assert new["duration_seconds"] == 90  # missing key added


def test_backfill_none_when_source_has_no_dose():
    assert _dose_backfill_value({"x": 1}, {"canonical_name": "y"}) is None


# ── reconcile sweep backfills existing (pre-fix) rows ───────────────────────


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows
        self._val = None

    def filter(self, clause):
        self._val = clause.right.value
        return self

    def first(self):
        return self._rows.get(self._val)


class _FakeDB:
    def __init__(self, rows):
        self._rows = rows
        self.committed = False

    def query(self, _model):
        return _FakeQuery(self._rows)

    def commit(self):
        self.committed = True


def _a_duration_based_cardiac_id() -> str:
    """A real duration-based (no reps/sets) cardiac registry exercise id."""
    from app.services.registry_index import get_registry

    for eid, ex in get_registry("cardiac").items():
        dd = ex.get("default_dosage") or {}
        if ("duration_seconds" in dd or "duration_minutes" in dd) and not (
            "reps" in dd or "sets" in dd
        ):
            return eid
    raise AssertionError("no duration-based cardiac exercise found in registry")


def test_reconcile_backfills_raw_only_row_with_consumable_envelope():
    """A row seeded by the OLD code (raw-only dosage_ranges) is upgraded in place
    to the normalized envelope the dose-clamp/synthesis reads. Insert-only seeding
    never revisits existing rows, so this sweep is how production rows get fixed."""
    eid = _a_duration_based_cardiac_id()
    row = ExerciseLibrary(
        exercise_id=eid,
        canonical_name=eid,
        # pre-fix shape: raw keys only, nothing the consumer can read
        dosage_ranges={"duration_seconds": 90, "tempo": "moderate"},
    )
    db = _FakeDB({eid: row})

    summary = reconcile_exercise_dose(db)

    assert summary["updated"] == 1
    assert db.committed is True
    assert row.dosage_ranges["reps_min"] == 1 and row.dosage_ranges["reps_max"] == 1
    assert "duration_min" in row.dosage_ranges  # now recognized as duration-based
    assert row.dosage_ranges["tempo"] == "moderate"  # curated raw value preserved


def test_reconcile_is_idempotent_on_already_normalized_row():
    # A row already carrying the FULL envelope this seeder emits (built from the
    # same registry entry) must not be re-written on a second sweep.
    from app.services.registry_index import get_registry

    eid = _a_duration_based_cardiac_id()
    entry = get_registry("cardiac")[eid]
    row = ExerciseLibrary(
        exercise_id=eid,
        canonical_name=eid,
        dosage_ranges=_dosage_ranges_from_entry(entry),
    )
    db = _FakeDB({eid: row})
    summary = reconcile_exercise_dose(db)
    assert summary["updated"] == 0  # nothing to add → no write
