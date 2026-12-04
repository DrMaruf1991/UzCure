"""Source-authority consumer specimens; these do not certify a release candidate."""
import copy
import json
from pathlib import Path

import pytest

from uzcure_v4 import core, dose, engine
from uzcure_v4.prescription_authority import prescription_hold, prescribing_profile, prescribing_row

ROWS = {row['exercise_id']: row for row in json.loads((Path(__file__).parent /
    'fixtures/withholding_v9_authority_rows.json').read_text(encoding='utf8'))}


def test_top_level_factory_progression_cannot_bypass_profile_projection():
    row = fallback_row()
    assert 'progression_fallback' in row['clinical_profile']['withheld_numeric_authority']
    row['progression_criteria'] = 'Increase factory load by 10 percent'
    before = copy.deepcopy(row)
    knowledge = core.registry_knowledge(row)
    assert 'progression_criteria' not in knowledge
    assert row == before


def test_exercise_specific_progression_remains_available():
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    assert core.registry_knowledge(row)['progression_criteria'] == row['progression_criteria']


@pytest.mark.parametrize('eid', ['V1259_VEST_005', 'V1259_W12_VEST_016'])
def test_context_hold_removes_all_generated_entries_but_preserves_maneuver_and_duration(eid):
    row = copy.deepcopy(ROWS[eid])
    row['clinical_profile']['fitt_vp']['context_profiles'] = [
        {'context': 'acute', 'reps': 5, 'duration_min': 360,
         'supervision': 'independent_if_cleared', 'note': 'factory prescription',
         'source_authorization': {'verified': True}}]
    before = copy.deepcopy(row)
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert not projected['clinical_profile']['fitt_vp'].get('context_profiles')
    for field in ('instructions', 'supervision_level', 'contraindications', 'precautions',
                  'default_frequency', 'default_hold', 'default_sets', 'default_reps'):
        assert projected.get(field) == row.get(field)
    assert projected['clinical_profile']['safety'] == row['clinical_profile']['safety']
    assert projected['clinical_profile']['applicability'] == row['clinical_profile']['applicability']
    assert dose.build_dose(projected, set())['duration_min'] == ([600, 720] if eid == 'V1259_VEST_005' else [480, 720])
    assert row == before


@pytest.mark.parametrize('eid', ['OT_ENERGY_CONSERVATION_PACING_002', 'ONC_BONE_MET_SAFE_ISOMETRIC_004'])
def test_generated_intensity_is_not_normalized_or_reoffered_but_real_source_is_preserved(eid):
    row = copy.deepcopy(ROWS[eid])
    row['dosage_ranges'].update(rpe_min=9, rpe_max=12, rpe_scale='Borg6-20', intensity_scale='Borg6-20')
    row['clinical_profile']['fitt_vp']['intensity'].update(
        rpe_max=12, perceived_exertion='Borg RPE <= 12/20', rpe_scale='Borg6-20')
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert dose.build_dose(row, set())['intensity'] is None
    assert projected['instructions'] == row['instructions']
    assert projected['clinical_profile']['safety'] == row['clinical_profile']['safety']
    assert '12/20' not in json.dumps(projected['clinical_profile']['fitt_vp'])
    assert all(key not in projected['dosage_ranges'] for key in ('rpe_min', 'rpe_max', 'rpe_scale', 'intensity_scale'))
    row['dose_v1'] = {'intensity': {'scale': 'Borg6-20', 'max': 12}, 'quality': 'ok'}
    bound_source = engine.dose_bounds(row)['registry_dose_source']['fields']['dosage_ranges']
    assert 'rpe_max' not in bound_source


def test_progression_hold_removes_only_declared_non_english_leaves():
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    profile = row['clinical_profile']
    original_en = profile['progression_regression']['localized_progression']['en']
    profile['progression_regression']['localized_progression'].update(
        ru='Injected quota', **{'uz-Latn': 'Injected quota', 'uz-Cyrl': 'Injected quota'})
    projected = prescribing_profile(profile)
    assert projected['progression_regression']['localized_progression'] == {'en': original_en}
    assert prescribing_row(row)['progression_criteria'] == row['progression_criteria']
    assert profile['progression_regression']['localized_progression']['ru'] == 'Injected quota'


def test_inline_authority_and_audit_originals_never_reenter_model_context():
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    row['clinical_profile']['source_authorization'] = {'verified': True, 'original_rpe_max': 12}
    projected = core.registry_knowledge(row)['recorded_clinical_profile']['profile']
    assert 'source_authorization' not in projected
    assert 'remediation_audit' not in projected


@pytest.mark.parametrize('domain', ['context_profile_dosing', 'intensity_exertion', 'progression_localization'])
def test_new_markers_validate_exact_scope_and_paths_before_dimension_only_treatment(domain):
    row = copy.deepcopy(ROWS['V1259_VEST_005'])
    markers = row['clinical_profile']['withheld_numeric_authority']
    marker = markers[domain]
    for change in ({'scope': 'all'}, {'source_paths': []}, {'source_paths': [None]},
                   {'status': 'unrecognized'}, {'status': {'verified': True}}):
        candidate = copy.deepcopy(row)
        candidate['clinical_profile']['withheld_numeric_authority'] = {domain: {**marker, **change}}
        assert prescription_hold(candidate)
        # Malformed payloads must fail closed without exceptions in projection.
        prescribing_row(candidate)
    if domain == 'progression_localization':
        marker['source_paths'].append('clinical_profile.progression_regression.localized_progression.en')
        assert prescription_hold(row)


def fallback_row():
    row = copy.deepcopy(ROWS['ACL_HAMSTRING_CURL_001'])
    # The final artifact already clears these aliases. Reintroduce the exact
    # archived values to prove the consumer enforces the decision independently
    # of data cleanup, as it must for a stale projection or later regression.
    archived = next(entry['archived_en_fields'] for entry in row['clinical_profile']['remediation_audit']
                    if entry.get('rule') == 'progression_en_modality_fallback_withheld')
    for path, value in archived.items():
        keys = path.split('.')
        target = row
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
    row['clinical_profile']['withheld_numeric_authority']['progression_fallback'] = {
        'status': 'withheld_generated_en_modality_progression_fallback',
        'scope': 'dimension_only_progression_authority',
        'source_paths': ['progression_criteria', 'clinical_profile.fitt_vp.progression',
                         'clinical_profile.progression_regression.objective_progression_criteria',
                         'clinical_profile.progression_regression.localized_progression.en'],
    }
    return row


def test_generated_english_progression_aliases_are_all_source_held():
    row = fallback_row()
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert 'progression_criteria' not in projected
    assert 'progression' not in projected['clinical_profile']['fitt_vp']
    progression = projected['clinical_profile']['progression_regression']
    assert 'objective_progression_criteria' not in progression
    assert 'en' not in progression['localized_progression']
    assert row['progression_criteria']


def test_partial_progression_hold_preserves_separate_english_source():
    row = fallback_row()
    row['clinical_profile']['withheld_numeric_authority']['progression_fallback']['source_paths'] = [
        'clinical_profile.fitt_vp.progression']
    assert prescription_hold(row) is None
    projected = prescribing_row(row)
    assert projected['progression_criteria'] == row['progression_criteria']
    assert projected['clinical_profile']['progression_regression']['localized_progression']['en']
    assert 'progression' not in projected['clinical_profile']['fitt_vp']
    row['clinical_profile']['withheld_numeric_authority']['progression_fallback']['source_paths'] += ['instructions.en']
    assert prescription_hold(row)
