"""The live compound-duration reproduction must retain its entire source at both model boundaries."""
import hashlib
import json

from uzcure_v4 import engine
from uzcure_v4.registry import Registry


def test_every_raw_dose_field_reaches_both_boundaries_without_numeric_invention():
    source = {"exercise_id": "UNPARSED_SOURCE", "canonical_name": "Fixture", "specialty": "test",
              "dosage_ranges": {"sets": 1, "reps": "8-10 stations x 12 reps", "work_minutes": 4,
                                "recovery_minutes": 3, "intensity": "source qualifier"},
              "default_hold": "10-15 minutes", "default_frequency": "during meals"}
    reg = Registry([source])
    row = reg.by_id[source['exercise_id']]
    plan = {"phases": [{"goal": "Fixture", "exercises": [{"exercise_id": row['exercise_id'],
             "need_id": "N1", "note": ""}]}], "statements": []}
    for offered in (engine.dose_bounds(row), engine.items_for_verify(plan, {}, reg, {'ex0_0'})[0]['registry']['dose_range']):
        assert offered['registry_dose_source']['fields']['dosage_ranges'] == source['dosage_ranges']
        assert offered['registry_dose_source']['fields']['default_hold'] == source['default_hold']
        assert 'reps' not in offered
    assert not engine.has_registry_dose(row)


def test_exact_seconds_are_preserved_at_the_model_boundary():
    reg = Registry([{'exercise_id': 'EXACT_SECONDS', 'canonical_name': 'Fixture', 'specialty': 'test',
                     'dosage_ranges': {'reps': '20 seconds'}}])
    assert engine.dose_bounds(reg.by_id['EXACT_SECONDS'])['duration_seconds'] == ['20', '20']


def test_typical_candidate_admission_uses_the_existing_complete_dose_contract():
    for value, expected in (({'sets': [1, 1]}, False), ({'reps': [1, 1]}, False),
                            ({'hold_s': [30, 30]}, False), ({'sets': [1, 1], 'hold_s': [30, 30]}, False),
                            ({'sets': [2, 3], 'reps': [5, 10]}, True),
                            ({'hold_s': [30, 30], 'reps': [2, 3]}, True),
                            ({'duration_min': [1, 2]}, True)):
        assert engine.has_registry_dose({'dose_v1': {'quality': 'ok', **value}}) is expected


def test_complete_counts_do_not_hide_an_unresolved_duration_statement():
    reg = Registry([{'exercise_id': 'CONFLICTING_AMOUNT', 'canonical_name': 'Fixture', 'specialty': 'test',
                     'dosage_ranges': {'sets': 2, 'reps': 10, 'duration_minutes': 20, 'duration_seconds': 30}}])
    row = reg.by_id['CONFLICTING_AMOUNT']
    assert row['dose_v1']['duration_withheld']
    assert not engine.has_registry_dose(row)


def _exported_receipt(row: dict) -> dict:
    contract = "registry-dose-review-export/1"
    dose_payload = {field: row.get(field) for field in engine.DOSE_REVIEW_FIELDS}
    digest = hashlib.sha256(
        json.dumps(
            {"contract": contract, "exercise_id": row["exercise_id"], "dose": dose_payload},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "contract": contract,
        "audit_id": 77,
        "review_id": "accept-duration-boundary-1",
        "row_id": 501,
        "registry_version": 3,
        "source_contract": "registry-metadata-source/3",
        "dose_sha256": digest,
    }


def _verify_dose_range(reg: Registry, exercise_id: str) -> dict:
    plan = {"phases": [{"goal": "Recorded goal", "exercises": [{
        "exercise_id": exercise_id, "need_id": "N1", "note": "",
    }]}], "statements": []}
    return engine.items_for_verify(plan, {}, reg, {"ex0_0"})[0]["registry"]["dose_range"]


def test_compound_duration_survives_author_and_verify_without_invented_total():
    statement = "observe 3 min then practice 2 min"
    reg = Registry([{
        "exercise_id": "DURATION_EVIDENCE_BOUNDARY", "canonical_name": "Source fixture",
        "specialty": "test", "dosage_ranges": {"sets": 1, "reps": statement, "frequency": "daily"},
    }])
    row = reg.by_id["DURATION_EVIDENCE_BOUNDARY"]
    plan = {"phases": [{"goal": "Recorded goal", "exercises": [{
        "exercise_id": row["exercise_id"], "need_id": "N1", "note": "",
    }]}], "statements": []}
    author = engine.dose_bounds(row)
    verify = engine.items_for_verify(plan, {}, reg, {"ex0_0"})[0]["registry"]["dose_range"]
    for offered in (author, verify):
        assert "duration_min" not in offered
        assert offered.get("duration_withheld") == row["dose_v1"]["duration_withheld"]
        assert any(part["text"] == statement for part in offered["duration_withheld"])
    assert not engine.has_registry_dose(row), "A set count alone does not resolve the withheld activity dose"


def test_unreviewed_defaults_are_preserved_but_not_promoted_to_numeric_authority():
    source = {"dose_v1": {"quality": "template_suspect"},
              "default_sets": "1", "default_reps": "10-20 minutes", "default_hold": "30"}
    offered = engine.dose_bounds(source)
    assert not any(key in offered for key in ("sets", "reps", "duration_min", "hold_s"))
    assert offered["source_defaults"] == {key: source[key] for key in ("default_sets", "default_reps", "default_hold")}
    assert offered["source_defaults_status"] == "unreviewed_not_numeric_bounds"


def test_unreviewed_template_defaults_and_independent_schedule_reach_author_and_verify():
    raw_rows = [
        {
            "exercise_id": f"TPL_DEFAULT_{i}",
            "canonical_name": f"Template fixture {i}",
            "specialty": f"sp_{i % 5}",
            "dosage_ranges": {"sets_min": 1, "sets_max": 3, "reps_min": 5, "reps_max": 10, "frequency": "3x/week"},
            "default_sets": "2",
            "default_reps": "15-20 min moderate",
            "default_hold": "30",
            "default_frequency": "before meals",
        }
        for i in range(25)
    ]
    reg = Registry(raw_rows)
    row = reg.by_id["TPL_DEFAULT_0"]
    assert row["dose_v1"]["quality"] == "template_suspect"
    assert not engine.has_registry_dose(row)
    author = engine.dose_bounds(row)
    verify = _verify_dose_range(reg, "TPL_DEFAULT_0")
    for offered in (author, verify):
        assert not any(key in offered for key in ("sets", "reps", "duration_min", "hold_s",
                                                  "sessions_per_day", "days_per_week"))
        assert offered["source_defaults"] == {
            "default_sets": "2", "default_reps": "15-20 min moderate", "default_hold": "30",
        }
        assert offered["source_defaults_status"] == "unreviewed_not_numeric_bounds"
        # Independent default_frequency is retained; suspect template dosage_ranges.frequency is NOT leaked.
        assert offered["schedule"]["raw"] == "before meals"
        assert offered["schedule"]["pattern"] == "event"


def test_valid_receipt_releases_template_with_compound_duration_but_blocks_sets_only_registry_dose():
    statement = "observe 3 min then practice 2 min"
    raw_rows = [
        {
            "exercise_id": f"TPL_COMPOUND_{i}",
            "canonical_name": f"Template compound {i}",
            "specialty": f"sp_{i % 5}",
            "dosage_ranges": {"sets": 1, "reps": statement, "frequency": "daily"},
            "default_sets": "1",
            "default_reps": statement,
            "default_frequency": "daily",
        }
        for i in range(25)
    ]
    raw_rows[0]["dose_review"] = _exported_receipt(raw_rows[0])
    reg = Registry(raw_rows)
    receipted = reg.by_id["TPL_COMPOUND_0"]
    unreceipted = reg.by_id["TPL_COMPOUND_1"]

    assert receipted["dose_v1"]["quality"] == "template_suspect"
    assert engine.has_current_dose_review(receipted)
    assert not engine.has_registry_dose(receipted)
    author = engine.dose_bounds(receipted)
    verify = _verify_dose_range(reg, "TPL_COMPOUND_0")
    for offered in (author, verify):
        assert offered.get("sets") == [1, 1]
        assert "duration_min" not in offered
        assert "source_defaults" not in offered
        assert "source_defaults_status" not in offered
        assert any(part["text"] == statement for part in offered["duration_withheld"])
        assert offered["days_per_week"] == [7, 7]

    # Peer without receipt stays unreviewed defaults only.
    assert not engine.has_current_dose_review(unreceipted)
    assert not engine.has_registry_dose(unreceipted)
    unrec_bounds = engine.dose_bounds(unreceipted)
    assert "sets" not in unrec_bounds
    assert unrec_bounds["source_defaults_status"] == "unreviewed_not_numeric_bounds"


def test_valid_receipt_releases_placeholder_and_template_exact_seconds():
    raw_rows = [
        {
            "exercise_id": f"TPL_SEC_{i}",
            "canonical_name": f"Template seconds {i}",
            "specialty": f"sp_{i % 5}",
            "dosage_ranges": {"sets": 2, "reps": "20 seconds", "frequency": "daily"},
        }
        for i in range(25)
    ]
    raw_rows[0]["dose_review"] = _exported_receipt(raw_rows[0])
    placeholder_sec = {
        "exercise_id": "AMPUPROS_005",
        "canonical_name": "Placeholder seconds fixture",
        "specialty": "amputee_prosthetic",
        "dosage_ranges": {"duration_seconds": 60, "sets": 2, "frequency": "daily"},
    }
    placeholder_sec["dose_review"] = _exported_receipt(placeholder_sec)
    raw_rows.append(placeholder_sec)

    reg = Registry(raw_rows)
    tpl = reg.by_id["TPL_SEC_0"]
    ph = reg.by_id["AMPUPROS_005"]

    assert engine.has_current_dose_review(tpl)
    assert engine.has_registry_dose(tpl)
    assert tpl["dose_v1"]["duration_seconds"] == ["20", "20"]
    assert engine.dose_bounds(tpl)["duration_min"] == [20 / 60, 20 / 60]

    assert engine.has_current_dose_review(ph)
    assert not engine.is_placeholder_dose(ph)
    assert engine.has_registry_dose(ph)
    assert ph["dose_v1"]["duration_seconds"] == ["60", "60"]
    assert engine.dose_bounds(ph)["duration_min"] == [1.0, 1.0]


def test_duration_withheld_is_copied_and_both_prompts_declare_evidence_scope():
    reg = Registry([{
        "exercise_id": "DURATION_COPY_CHECK", "canonical_name": "Copy fixture",
        "specialty": "test", "dosage_ranges": {"sets": 1, "reps": "4 min work / 3 min rest", "frequency": "daily"},
    }])
    row = reg.by_id["DURATION_COPY_CHECK"]
    offered = engine.dose_bounds(row)
    offered["duration_withheld"][0]["text"] = "mutated"
    assert row["dose_v1"]["duration_withheld"][0]["text"] == "4 min work / 3 min rest"
    for prompt in (engine.AUTHOR_SYS, engine.VERIFY_SYS):
        assert "duration_withheld" in prompt
        assert "source_defaults" in prompt
        assert "unreviewed_not_numeric_bounds" in prompt
