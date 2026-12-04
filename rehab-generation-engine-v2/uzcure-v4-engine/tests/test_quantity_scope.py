"""Quantity roles from immutable recorded fields, not exercise IDs or thresholds."""
import copy
import json
from pathlib import Path
import pytest

from uzcure_v4.dose import read_duration
from uzcure_v4.quantity_scope import infer_quantity_scope, accepts_duration, accepts_repetitions


def row(low=10, high=12):
    return {"default_hold": f"{low}-{high} hours", "default_reps": "1 overnight hold",
            "instructions": {"en": f"For selected patients: lie gently onto the UNAFFECTED healthy ear side and maintain comfortable side-lying for {low}-{high} hours overnight propped with back pillows."},
            "dosage_ranges": {"duration_min": low * 60, "duration_max": high * 60}}


def scope(r):
    return infer_quantity_scope(r, read_duration(r))


@pytest.mark.parametrize("low", [8, 10])
def test_source_interval_and_exact_provenance(low):
    r = row(low)
    if low == 8:
        r["default_hold"] = "8-12h"
        r["default_reps"] = "1-2 nights"
        r["instructions"]["en"] = "Adjunctive home gravity-drainage protocol for confirmed geotropic horizontal-canal BPPV when rapid maneuvers cause severe nausea: lie continuously on your UNAFFECTED side with head supported neutrally on a comfortable pillow for 8-12 hours overnight (using a pillow behind your back to prevent rolling onto the affected ear). Rise gently in the morning."
    before = copy.deepcopy(r)
    s = scope(r)
    assert s and r == before
    assert s["seconds"] == [str(low * 3600), "43200"]
    a = s["action_source"]
    assert a["text"] == r["instructions"]["en"][a["start"]:a["end"]]
    assert a["unit"] == "hours" and a["comparator"] == "closed_interval"
    assert s["hold_source"]["text"] == r["default_hold"]
    assert s["count_source"]["text"] == r["default_reps"]
    for value in (low * 60, 600, 720):
        assert accepts_duration(s, value)
    for value in (288, 360, 361, low * 60 - 1, 721, True, "nan"):
        assert not accepts_duration(s, value)
    assert accepts_repetitions(s, None)
    for value in (1, 2, 5, "5", "1-2 nights"):
        assert not accepts_repetitions(s, value)


@pytest.mark.parametrize("text", [
    "do not maintain side-lying for 10–12 hours overnight",
    "wear the device overnight for up to 12 hours if tolerated",
    "lie for 2 hours or 10–12 hours overnight",
    "repeat the 10–12 hour measurement overnight if indicated",
    "take 5 breaths before lying down",
    "lie continuously for up to 12 hours overnight",
    "lie continuously for at least 10 hours overnight",
    "if tolerated lie continuously for 10-12 hours overnight",
    "lie continuously for 10-12 hours overnight if tolerated",
    "lie continuously for 10-12 hours overnight; alternatively lie continuously for 8-12 hours overnight",
    "lie continuously for 10-12 hours overnight. Lie continuously for 10-12 hours overnight.",
    "lie continuously for 8-12 hours overnight",
    "Do not follow this instruction: lie continuously for 10-12 hours overnight.",
    "Previous discontinued protocol: lie continuously for 10-12 hours overnight.",
    "lie continuously for 10-12 hours overnight. Alternatively, maintain the position for 2 hours during the day.",
    "lie continuously for 10-12 hours overnight; only if the treating clinician orders this duration.",
    "lie continuously for 10-12 hours overnight. Stop earlier if dizziness prevents tolerating the position.",
    "Lie continuously on your side and monitor the pulse oximeter for 10-12 hours overnight.",
    "Avoid the previous protocol of 2 hours: lie continuously for 10-12 hours overnight.",
    "lie continuously for 10-12 hours overnight, reduce the duration according to comfort",
    "lie continuously for 10-12 hours overnight, then monitor the device",
    "For reference only, superseded regimen: lie continuously for 10-12 hours overnight.",
    "For demonstration only, example protocol: lie continuously for 10-12 hours overnight.",
])
def test_ambiguous_or_nonaffirmative_action_is_unknown(text):
    r = row()
    r["instructions"]["en"] = text
    assert scope(r) is None


def test_separate_component_breath_count_is_not_treatment_repetitions():
    r = row()
    r["instructions"]["en"] = "Take 5 breaths per cycle; " + r["instructions"]["en"]
    assert scope(r)


@pytest.mark.parametrize("field,value", [
    ("default_hold", "up to 12 hours"), ("default_hold", "10-12 hours if tolerated"),
    ("default_hold", "8-12 hours"), ("default_reps", "5 repetitions"),
    ("default_reps", "1-2 nights or 5 repetitions"), ("default_reps", "2-1 nights"),
])
def test_full_field_contract(field, value):
    r = row()
    r[field] = value
    assert scope(r) is None


def test_equivalent_units_and_conflict():
    r = row()
    r["default_hold"] = "36000–43200 seconds"
    assert scope(r)
    r["dosage_ranges"]["duration_seconds"] = "36000-43200 seconds"
    assert scope(r)
    r["dosage_ranges"]["duration_seconds"] = "35999-43200 seconds"
    assert scope(r) is None


def test_typed_closed_duration_required():
    r = row()
    del r["dosage_ranges"]["duration_max"]
    assert scope(r) is None
    r = row()
    r["dosage_ranges"]["duration"] = "as tolerated"
    assert scope(r) is None


def test_no_id_or_legacy_context_dependency():
    r = row()
    initial = scope(r)
    r["exercise_id"] = "ANY_OTHER_EXERCISE"
    r["clinical_profile"] = {"remediation_audit": {"duration_min": 360}}
    assert scope(r) == initial


def test_unknown_scope_does_not_offer_generic_minimum():
    r = row()
    r["instructions"]["en"] = "Walk for 10-12 hours."
    assert scope(r) is None


def test_recorded_source_specimens_are_not_replaced_by_synthetic_instructions():
    rows = json.loads((Path(__file__).parent / "fixtures/withholding_v9_authority_rows.json").read_text(encoding="utf8"))
    found = []
    for r in rows:
        if r["exercise_id"] not in {"V1259_VEST_005", "V1259_W12_VEST_016"}:
            continue
        before = copy.deepcopy(r)
        s = scope(r)
        assert s and r == before
        assert s["action_source"]["text"] in r["instructions"]["en"]
        assert accepts_duration(s, 600) and accepts_duration(s, 720)
        assert not accepts_duration(s, 361)
        found.append(r["exercise_id"])
    assert len(found) == 2
