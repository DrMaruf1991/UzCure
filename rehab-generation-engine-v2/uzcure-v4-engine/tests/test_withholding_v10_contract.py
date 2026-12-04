"""V10.2 marker semantics, independently of cleaned registry artifacts."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from uzcure_v4 import core, dose, engine
from uzcure_v4.prescription_authority import prescription_hold, prescribing_row

CONTRACT = json.loads((Path(__file__).parent / 'fixtures/withholding_v10_contract.json').read_text())
DOMAINS = ['intensity_exertion', 'fitt_modality_template', 'factory_quantity_lineage', 'factory_default_filler']


def specimen(domain, paths=None):
    spec = CONTRACT['v10_dimension_markers'][domain]
    marker = dict(status=spec['allowed_statuses'][0], scope=spec['scope'],
                  source_paths=paths if paths is not None else spec.get('exact_source_paths', spec.get('allowed_source_paths_subset')))
    return dict(exercise_id='SYNTHETIC_SOURCE_LINEAGE', version=1, specialty='synthetic', instructions={'en': 'Use Borg CR10 <= 3-4/10 only under the stated protocol; stop with symptoms.'},
                supervision_level='supervised', precautions=['Stop with symptoms'],
                default_sets='3', default_reps='12', default_hold='5', default_frequency='daily',
                dosage_ranges=dict(sets_min=3, sets_max=3, reps_min=12, reps_max=12, hold_seconds=5,
                                   duration_min=10, duration_max=20, rest_seconds=60,
                                   frequency='daily', rpe_min=12, rpe_max=14, rpe_scale='Borg6-20'),
                clinical_profile=dict(withheld_numeric_authority={domain:marker},
                    safety={'stop_criteria':['Chest discomfort'], 'source_limit':'80-90% peak work rate'},
                    fitt_vp=dict(type='factory type', tempo='factory tempo', volume='factory volume',
                                 rest_between_reps_s=60, rest_between_sets_s=60,
                                 frequency='daily',time='20 min',dosage_descriptions={'en':'3 x 12'},
                                 intensity={'rpe_max':14,'perceived_exertion':'Borg 14/20','heart_rate_target':'60% HRR'},
                                 context_profiles=[{'rpe_cap':14,'note':'source qualifier'}]),
                    remediation_audit=[{'original':'ARCHIVE_SENTINEL_69'}]))


def at(row,path):
    for key in path.split('.'):
        if not isinstance(row,dict) or key not in row:
            return None
        row=row[key]
    return row


@pytest.mark.parametrize('domain',DOMAINS)
def test_exact_contract_accepts_dimension_not_whole_activity(domain):
    row=specimen(domain)
    assert prescription_hold(row) is None


@pytest.mark.parametrize('domain',DOMAINS)
def test_removed_values_cannot_return_through_projection_normalization_or_prompt_bounds(domain):
    row=specimen(domain)
    before=copy.deepcopy(row)
    projected=prescribing_row(row)
    for path in row['clinical_profile']['withheld_numeric_authority'][domain]['source_paths']:
        assert at(projected,path) is None, path
    knowledge=core.registry_knowledge(row)
    assert 'ARCHIVE_SENTINEL_69' not in json.dumps(knowledge)
    assert projected['instructions']==before['instructions']
    assert projected['clinical_profile']['safety']==before['clinical_profile']['safety']
    assert row==before
    normalized=dose.normalize_rows([row])[0]['dose_v1']
    # A stale cache is not a source of authority for either AUTHOR or VERIFY bounds.
    row['dose_v1']={'quality':'ok','sets':[3,3],'reps':[12,12],'intensity':{'scale':'Borg6-20','max':14}}
    bounds=engine.dose_bounds(row)
    assert 'source_hold' not in bounds
    if domain=='factory_quantity_lineage':
        assert all(normalized[key] is None for key in ('sets','reps','hold_s','duration_min','intensity'))
        assert normalized['schedule']['pattern']=='unknown'
        assert not dose.explicit_default_bounds(row)
        assert all(key not in bounds for key in ('sets','reps','hold_s','duration_min','intensity'))
    elif domain=='intensity_exertion':
        assert normalized['intensity'] is None
        assert normalized['duration_min']==[10,20]
        assert 'rpe_cap' not in projected['clinical_profile']['fitt_vp']['context_profiles'][0]


@pytest.mark.parametrize('domain',DOMAINS)
@pytest.mark.parametrize('change',[{'scope':'approved'},{'status':'verified'},{'source_paths':[]},
                                  {'source_paths':[None]},{'source_paths':['instructions.en']}])
def test_malformed_contract_fails_closed(domain,change):
    row=specimen(domain)
    row['clinical_profile']['withheld_numeric_authority'][domain].update(change)
    assert prescription_hold(row)


@pytest.mark.parametrize('domain',['fitt_modality_template','factory_default_filler'])
def test_subset_removes_only_specified_source_paths(domain):
    spec=CONTRACT['v10_dimension_markers'][domain]
    for path in spec['allowed_source_paths_subset']:
        row=specimen(domain,[path])
        assert prescription_hold(row) is None
        result=prescribing_row(row)
        assert at(result,path) is None
        for other in spec['allowed_source_paths_subset']:
            if other!=path:
                assert at(result,other)==at(row,other)


def test_unmarked_genuine_quantities_and_clinical_holds_remain():
    row=specimen('factory_quantity_lineage')
    row['clinical_profile'].pop('withheld_numeric_authority')
    assert prescribing_row(row)==row
    assert dose.build_dose(row,set())['reps']==[12,12]
    row['clinical_profile']['withheld_numeric_authority']={'hold':{'status':'withheld_narrative_default_hold_conflict'}}
    assert prescription_hold(row)


@pytest.mark.parametrize('domain',DOMAINS)
def test_author_and_verify_use_same_projected_source_with_full_source_safety(domain):
    row=specimen(domain)
    row['canonical_name']='Synthetic source lineage exercise'
    row['dose_v1']={'quality':'ok','sets':[3,3],'reps':[12,12]}
    author=core.card(row)
    author['dose_range']=engine.dose_bounds(row)
    exercise=dict(exercise_id=row['exercise_id'],need_id='N1',note='Preserve genuine source qualifiers')
    plan=dict(phases=[dict(name='phase',goal='goal',exercises=[exercise],
                          progression=dict(text='',source_ids=[],unsourced=True))],statements=[],needs_disposition=[])
    verifier=engine.items_for_verify(plan,{'assess':{}},SimpleNamespace(by_id={row['exercise_id']:row}),{'ex0_0'})[0]
    assert verifier['registry']['dose_range']==author['dose_range']
    assert verifier['registry']['recorded_clinical_profile']==author['recorded_clinical_profile']
    assert verifier['registry_instruction_en']==row['instructions']['en']
    profile=verifier['registry']['recorded_clinical_profile']['profile']
    assert profile['safety']==row['clinical_profile']['safety']
    assert 'remediation_audit' not in profile
    for path in row['clinical_profile']['withheld_numeric_authority'][domain]['source_paths']:
        if path.startswith('clinical_profile.'):
            assert at({'clinical_profile':profile},path) is None
    if domain=='factory_quantity_lineage':
        assert not any(author['dose_range'].get(key) for key in ('sets','reps','hold_s','duration_min','source_defaults'))


@pytest.mark.parametrize('domain',DOMAINS)
def test_duplicate_or_extra_paths_are_not_authority(domain):
    row=specimen(domain)
    marker=row['clinical_profile']['withheld_numeric_authority'][domain]
    paths=marker['source_paths']
    marker['source_paths']=paths+[paths[0]]
    assert prescription_hold(row)
    marker['source_paths']=paths+['clinical_profile.safety']
    assert prescription_hold(row)


def test_intensity_v9_v10_scopes_cannot_be_mixed_or_narrowed():
    row=specimen('intensity_exertion')
    marker=row['clinical_profile']['withheld_numeric_authority']['intensity_exertion']
    new_paths=list(marker['source_paths'])
    old_paths=[p for p in new_paths if not p.endswith('.heart_rate_target')]
    for status in ('withheld_factory_intensity_targets','withheld_unverified_generated_numeric_rpe'):
        marker.update(status=status,scope='dimension_only_intensity_authority',source_paths=new_paths)
        assert prescription_hold(row) is None
        marker['source_paths']=old_paths
        assert prescription_hold(row)
    marker.update(status='withheld_unverified_generated_numeric_rpe',scope='dimension_only_exertion_scale',source_paths=old_paths)
    assert prescription_hold(row) is None
    # V9 does not itself claim authority to remove an independent heart-rate target.
    assert prescribing_row(row)['clinical_profile']['fitt_vp']['intensity']['heart_rate_target']=='60% HRR'
    marker['status']='withheld_factory_intensity_targets'
    assert prescription_hold(row)


def test_quantity_contract_cannot_silently_omit_one_alias():
    row=specimen('factory_quantity_lineage')
    marker=row['clinical_profile']['withheld_numeric_authority']['factory_quantity_lineage']
    original=list(marker['source_paths'])
    for path in original:
        marker['source_paths']=[p for p in original if p!=path]
        assert prescription_hold(row)


@pytest.mark.parametrize('eid',['ACL_BALANCE_SINGLE_001','AMPUPROS_001'])
def test_actual_v10_archived_factory_fields_cannot_reenter_dose(eid):
    # Exact two-row specimen from V10 ed06d4e4a3c3f528c2ca2e53981c3a8792a9620c0248b5c121b312547adbe4f6.
    # This fixture is consumer evidence, not clinical clearance of the candidate.
    rows=json.loads((Path(__file__).parent/'fixtures/withholding_v10_rows.json').read_text(encoding='utf8'))
    row=next(r for r in rows if r['exercise_id']==eid)
    original=copy.deepcopy(row)
    markers=row['clinical_profile']['withheld_numeric_authority']
    declared={p for domain,marker in markers.items() if domain in DOMAINS for p in marker['source_paths']}
    restored=[]
    for audit in row['clinical_profile']['remediation_audit']:
        archived=audit.get('archived_fields',{})
        if audit.get('rule')=='unproven_v5_bulk_quantity_withheld':
            archived={({'fitt_vp_frequency':'clinical_profile.fitt_vp.frequency',
                        'fitt_vp_time':'clinical_profile.fitt_vp.time'}.get(k,k)):v
                      for k,v in audit['archived_quantities'].items()}
        for path,value in archived.items():
            if path not in declared:
                continue
            keys=path.split('.')
            parent=row
            for key in keys[:-1]:
                if not isinstance(parent.get(key),dict):
                    parent[key]={}
                parent=parent[key]
            parent[keys[-1]]=copy.deepcopy(value)
            restored.append(path)
    assert restored
    assert prescription_hold(row) is None
    projected=prescribing_row(row)
    assert all(at(projected,path) is None for path in restored)
    assert projected['instructions']==original['instructions']
    assert projected['clinical_profile']['safety']==original['clinical_profile']['safety']
    # Reintroducing the exact archived material cannot change interpreted dose.
    assert dose.build_dose(row,set())==dose.build_dose(original,set())
    assert engine.dose_bounds(row)==engine.dose_bounds(original)
