"""Consumer regressions from the captured v4 correction artifact (no patient data)."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

from uzcure_v4 import core, dose, engine
from uzcure_v4.prescription_authority import prescription_hold, prescribing_row, authored_dimension_violations

ROWS = {r['exercise_id']: r for r in json.loads(
    (Path(__file__).parent / 'fixtures/withholding_v4_rows.json').read_text(encoding='utf8'))}


def test_actual_profile_does_not_republish_disputed_audit_numbers():
    row = ROWS['ACL_BIKE_001']
    projected = core.registry_knowledge(row)['recorded_clinical_profile']['profile']
    marker = projected['withheld_numeric_authority']['rest']
    assert 'original_rest_seconds' not in marker
    assert marker['status'] == 'withheld_rest_authority_conflict'
    assert row['clinical_profile']['withheld_numeric_authority']['rest']['original_rest_seconds'] == 55


def test_actual_remediation_audit_is_not_prescribing_context():
    projected = core.registry_knowledge(ROWS['V1259_BURN_055'])['recorded_clinical_profile']['profile']
    assert 'remediation_audit' not in projected


def test_unparsed_localization_does_not_hold_independent_activity():
    row = copy.deepcopy(ROWS['ACL_PATELLAR_MOB_001'])
    assert prescription_hold(row) is None


def test_infant_marker_prevents_reintroduced_adult_intensity():
    row = copy.deepcopy(ROWS['NEONINFA_001'])
    row['dosage_ranges'].update(rpe_max=14, rpe_min=11)
    assert dose.build_dose(row, set())['intensity'] is None


def test_behavioral_marker_blocks_template_counts_and_default_fallback():
    row = copy.deepcopy(ROWS['PAINV3_006'])
    row['dosage_ranges'].update(sets_min=1, sets_max=3, reps_min=5, reps_max=15)
    row.update(default_sets='1-3', default_reps='5-15')
    parsed = dose.build_dose(row, set())
    assert parsed['sets'] is None and parsed['reps'] is None
    assert parsed['duration_min'] == [10, 20]
    defaults = dose.explicit_default_bounds(row)
    assert 'sets' not in defaults and 'reps' not in defaults


def test_repetition_scope_preserves_seconds_but_refuses_count_bounds():
    row = copy.deepcopy(ROWS['ACL_BALANCE_SINGLE_001'])
    row['dosage_ranges'].update(reps_min=5, reps_max=10)
    parsed = dose.build_dose(row, set())
    assert parsed['reps'] is None
    assert dose.explicit_default_bounds(row)['duration_min'] == [.5, 1]


def test_held_rest_never_reappears_in_source_projection_and_source_unchanged():
    row = copy.deepcopy(ROWS['ACL_BIKE_001'])
    row['dosage_ranges'].update(rest_sec=45, rest_seconds_min=60, rest_seconds_max=180)
    row['clinical_profile']['fitt_vp']['context_profiles'][0]['rest_seconds'] = 45
    before = copy.deepcopy(row)
    projected = prescribing_row(row)
    assert not any(k.startswith('rest_') for k in projected['dosage_ranges'])
    assert 'rest_seconds' not in projected['clinical_profile']['fitt_vp']['context_profiles'][0]
    assert dose.build_dose(projected, set())['duration_min'] == dose.build_dose(before, set())['duration_min']
    assert row == before


def test_fitt_time_hold_does_not_suppress_independent_duration_source():
    row = copy.deepcopy(ROWS['ACL_BIKE_001'])
    row['clinical_profile']['withheld_numeric_authority'] = {
        'fitt_time': {'status': 'withheld_ambiguous_bare_number', 'original': '15'}}
    row['clinical_profile']['fitt_vp']['time'] = '15'
    row['default_reps'] = '10-30 minutes'
    projected = prescribing_row(row)
    assert 'time' not in projected['clinical_profile']['fitt_vp']
    assert dose.build_dose(projected, set())['duration_min'] == [10, 30]


def test_inverted_minimum_does_not_invent_scale_from_remaining_ceiling():
    row = copy.deepcopy(ROWS['ACL_BIKE_001'])
    row['clinical_profile']['withheld_numeric_authority'] = {
        'rpe_min': {'status': 'withheld_inverted_lower_bound'}}
    row['dosage_ranges'].update(rpe_min=14, rpe_max=8)
    assert dose.build_dose(row, set())['intensity'] is None
    row['dosage_ranges']['rpe_scale'] = 'Borg6-20'
    assert dose.build_dose(row, set())['intensity'] == {'scale': 'Borg6-20', 'max': 8}


def test_forbidden_dimension_cannot_be_reintroduced_in_note_or_adaptation():
    row = ROWS['NEONINFA_001']
    assert authored_dimension_violations(row, {'note': 'Target Borg 12/20', 'intensity': None})
    assert authored_dimension_violations(row, {'adaptation': 'Use 60% HRR', 'intensity': None})
    assert not authored_dimension_violations(row, {'note': 'Caregiver monitors comfort', 'intensity': None})


def test_cached_numeric_dose_and_current_receipt_cannot_override_dimension_hold():
    row = copy.deepcopy(ROWS['PAINV3_006'])
    row['dose_v1'] = {'sets': [1, 3], 'reps': [5, 15], 'quality': 'ok'}
    row['dose_review'] = {
        'contract': engine.DOSE_REVIEW_EXPORT_CONTRACT,
        'source_contract': engine.DOSE_REVIEW_SOURCE_CONTRACT,
        'row_id': 1, 'audit_id': 1, 'registry_version': row['version'],
        'review_id': 'synthetic-source-only-receipt',
        'dose_sha256': engine._exported_dose_digest(row),
    }
    assert engine.has_current_dose_review(row)
    bounds = engine.dose_bounds(row)
    assert 'sets' not in bounds and 'reps' not in bounds
    assert bounds['duration_min'] == [10, 20]


def test_actual_checker_and_render_refuse_authored_dimension_in_all_languages():
    row = copy.deepcopy(ROWS['NEONINFA_001'])
    row['dose_v1'] = dose.build_dose(row, set())
    eid = row['exercise_id']
    reg = SimpleNamespace(by_id={eid: row})
    exercise = dict(exercise_id=eid, need_id='N1', note='Target Borg 12/20',
                    side='not_applicable', sets=1, reps=1, hold_seconds=None,
                    duration_minutes=None, sessions_per_day=1, days_per_week=1, intensity=None)
    plan = dict(phases=[dict(name='case', goal='projection',
                            progression=dict(text='', source_ids=[], unsourced=True), exercises=[exercise])],
                statements=[], doctor_questions=[], needs_disposition=[], uncovered_needs=[])
    ctx = dict(by_need={'N1': [eid]}, duration=None, evidence_ids=[],
               assess=dict(facts=[], restrictions=[], medications=[], care_needs=[], retrieval_needs=[dict(id='N1')]))
    issues, _ = engine.check(plan, ctx, reg)
    assert any(issue.get('code') == 'REGISTRY_DIMENSION_HOLD' for issue in issues)
    rendered = engine.render(plan, reg, 'en')
    assert all(not view['phases'][0]['exercises'] for view in rendered.values())
    # Independent developmental exercise remains eligible after the bad authored
    # number is removed; its source is not globally blacklisted.
    exercise['note'] = 'Caregiver monitors comfort'
    issues, _ = engine.check(plan, ctx, reg)
    assert not any(issue.get('code') == 'REGISTRY_DIMENSION_HOLD' for issue in issues)
    assert all(view['phases'][0]['exercises'] for view in engine.render(plan, reg, 'en').values())


def volume_row():
    return json.loads((Path(__file__).parent / 'fixtures/withholding_v5_volume_row.json').read_text(encoding='utf8'))


def test_v5_volume_localization_holds_only_generated_description_not_activity():
    row = volume_row()
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert projected['default_reps'] == 'observe 3 min then practice 2 min'
    assert projected['default_sets'] == row['default_sets']
    other_dispositions = copy.deepcopy(row)
    other_dispositions['clinical_profile']['withheld_numeric_authority'].pop('volume_localization')
    assert projected['dosage_ranges'] == prescribing_row(other_dispositions)['dosage_ranges']
    assert 'dosage_descriptions' not in projected['clinical_profile']['fitt_vp']
    assert prescription_hold(projected) is None
    assert prescribing_row(projected) == projected
    assert 'reps' not in dose.explicit_default_bounds(row)
    assert 'duration_min' not in dose.explicit_default_bounds(row)
    bounds = engine.dose_bounds(row)
    assert 'source_hold' not in bounds
    assert row['clinical_profile']['fitt_vp']['dosage_descriptions']


def test_volume_localization_scope_and_source_paths_must_match_supported_contract():
    for override in ({'scope': 'whole_instruction'}, {'scope': None}, {'source_paths': []},
                     {'source_paths': ['instructions.en']}, {'status': 'withheld_volume_unknown'}):
        row = volume_row()
        row['clinical_profile']['withheld_numeric_authority']['volume_localization'].update(override)
        assert prescription_hold(row)
    row = volume_row()
    row['clinical_profile']['withheld_numeric_authority']['neck_float_device_safety'] = {
        'status': 'withheld_device_age_clinical_review_required'}
    assert prescription_hold(row)


def v6_hold_rows():
    return {r['exercise_id']: r for r in json.loads((Path(__file__).parent /
        'fixtures/withholding_v6_hold_rows.json').read_text(encoding='utf8'))}


def test_v6_unparsed_hold_localization_preserves_full_source_and_independent_dose():
    row = v6_hold_rows()['AMP_PREPROSTH_CONTRACTURE_HIP_001']
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert projected['default_hold'] == '15-20 min prone stretch'
    assert projected['default_sets'] == row['default_sets']
    assert projected['default_reps'] == row['default_reps']
    assert 'dosage_descriptions' not in projected['clinical_profile']['fitt_vp']
    assert prescription_hold(projected) is None
    assert prescribing_row(projected) == projected
    assert 'hold_s' not in dose.explicit_default_bounds(projected)
    assert row['clinical_profile']['fitt_vp']['dosage_descriptions']


def test_actual_up_to_two_second_hold_remains_upper_limit_not_exact_interval():
    row = v6_hold_rows()['ANKLE_ACHIL_ECCENTRIC_001']
    assert row['default_hold'] == 'up to 2 seconds'
    parsed = dose.build_dose(row, set())
    assert parsed['hold_s'] is None
    assert parsed['quantity_limits']['hold_s']['min'] is None
    assert parsed['quantity_limits']['hold_s']['max'] == 2
    assert 'hold_s' not in dose.explicit_default_bounds(row)


def test_v6_extra_unrecognized_source_path_does_not_expand_display_only_scope():
    row = v6_hold_rows()['AMP_PREPROSTH_CONTRACTURE_HIP_001']
    marker = row['clinical_profile']['withheld_numeric_authority']['volume_localization']
    marker['source_paths'].append('instructions.en')
    assert prescription_hold(row)
