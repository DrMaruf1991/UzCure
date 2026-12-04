"""Producer contracts: explicit source quantities and citations, no generated authority."""
import copy
import inspect
from pathlib import Path
import pytest
from tools.registry_v1262 import v1262_common as C


def arguments():
    args={name:'recorded source' for name,p in inspect.signature(C.build_record).parameters.items() if p.default is inspect.Parameter.empty}
    args.update(exercise_id='PRODUCER_1',canonical_name='Recorded task',specialty='msk',frequency_key='daily',difficulty_rank=1,applicable_conditions=['recorded_condition'],allowed_phases=['recorded_phase'],icf_codes=['d450'],equipment_codes=['none'],contraindications=['recorded contraindication'],precautions=['recorded precaution'],sets_range=(2,3),reps_range=(5,8),duration_min_range=None,hold_sec_range=(10,20),rest_sec=7,rpe_range=(8,10),safety_level='low',breathing_mode='passive')
    if args['frequency_key'] not in C.FREQ_MAP:args['frequency_key']=next(iter(C.FREQ_MAP))
    return args


@pytest.fixture(autouse=True)
def pinned_catalogue(monkeypatch):
    monkeypatch.setattr(C,'PMIDS_PATH',Path(C.__file__).with_name('verified_v1262_pmids.json'))
    monkeypatch.setattr(C,'_pmids',None,raising=False)


def test_rest_is_exact_not_floored_or_id_jittered():
    args=arguments()
    for eid in ('PRODUCER_1','PRODUCER_2','PRODUCER_3','PRODUCER_4'):
        row=C.build_record(**dict(args,exercise_id=eid))
        assert row['dosage_ranges']['rest_sec']==7
        assert row['clinical_profile']['fitt_vp']['rest_seconds']==7


def test_absent_duration_stays_absent():
    row=C.build_record(**arguments())
    assert row['clinical_profile']['fitt_vp']['time'] is None


def test_hold_range_is_not_collapsed_to_upper_scalar():
    row=C.build_record(**arguments())
    assert row['dosage_ranges']['hold_min']==10
    assert row['dosage_ranges']['hold_max']==20
    assert 'hold_seconds' not in row['dosage_ranges']


def test_unqualified_rpe_does_not_become_numeric_authority():
    row=C.build_record(**arguments())
    assert 'rpe_min' not in row['dosage_ranges']
    assert row['clinical_profile']['fitt_vp']['intensity']['rpe_min'] is None


def test_domain_and_offset_do_not_assign_citations():
    row=C.build_record(**arguments())
    assert row['evidence_pmids']==[]
    assert row['evidence_source'] is None


def source_context():
    return dict(population='recorded population',intervention='recorded intervention',claim='recorded claim',source_locator='recorded source section')


def test_explicit_duration_and_fixed_hold_remain_exact():
    row=C.build_record(**dict(arguments(),duration_min_range=(12,18),hold_sec_range=(5,5)))
    assert row['clinical_profile']['fitt_vp']['time']=='12-18 min'
    assert row['dosage_ranges']['duration_min']==12
    assert row['dosage_ranges']['duration_max']==18
    assert row['dosage_ranges']['hold_seconds']==5
    assert row['applicable_conditions']==['recorded_condition']
    assert row['allowed_phases']==['recorded_phase']


@pytest.mark.parametrize('scale,bounds',[('Borg 6-20',(8,10)),('RPE 0-10',(8,10))])
def test_explicit_instrument_is_retained_without_conversion(scale,bounds):
    from tools.registry_v1262 import remediate_v1262 as R
    row=C.build_record(**dict(arguments(),rpe_range=bounds,rpe_scale=scale,rpe_source_context=source_context()))
    R.reconcile_source_authority(row)
    assert (row['dosage_ranges']['rpe_min'],row['dosage_ranges']['rpe_max'])==bounds
    assert row['clinical_profile']['fitt_vp']['intensity']['en']==f'{scale} 8-10'
    from uzcure_v4 import dose
    assert dose.normalize_rows([row])[0]['dose_v1']['intensity']=={'scale':scale.replace(' ',''),'max':10}


def test_legacy_numeric_conversion_is_withheld_without_erasing_other_targets():
    from tools.registry_v1262 import remediate_v1262 as R
    row=C.build_record(**arguments());cp=row['clinical_profile'];cp.pop('remediation_audit')
    row['dosage_ranges'].update(rpe_min=8,rpe_max=10,heart_rate_max=110,workload_watts=20)
    cp['fitt_vp']['intensity'].update(en='Borg 6-20 8-10',ru='Independent qualitative cue',rpe_min=8,rpe_max=10)
    instructions=copy.deepcopy(row['instructions'])
    R.reconcile_source_authority(row)
    assert 'rpe_min' not in row['dosage_ranges']
    assert row['dosage_ranges']['heart_rate_max']==110
    assert row['dosage_ranges']['workload_watts']==20
    assert cp['fitt_vp']['intensity']['ru']=='Independent qualitative cue'
    assert row['instructions']==instructions
    assert cp['remediation_audit']['unqualified_rpe_before']['dosage_ranges']==dict(rpe_min=8,rpe_max=10)


def test_supplied_citation_preserved_separately_from_direct_claim():
    catalogue=C.load_verified_pmids();pmid=next(iter(catalogue['by_pmid']))
    row=C.build_record(**dict(arguments(),source_pmids=(pmid,)))
    assert row['evidence_pmids']==[]
    assert row['evidence_provenance']['source_pmids']==[pmid]
    assert row['evidence_provenance']['applicability_status']=='not_established'
    row=C.build_record(**dict(arguments(),source_pmids=(pmid,),evidence_qualification=source_context()))
    assert row['evidence_pmids']==[]
    assert row['evidence_source'] is None and row['evidence_level'] is None
    assert row['approval_status']=='pending_review'
    assert row['governance_tier']=='REVIEW_REQUIRED'
    assert row['evidence_provenance']['qualification']==source_context()
    assert row['evidence_provenance']['applicability_status']=='not_established'


def test_remediator_never_rotates_or_replaces_supplied_citations():
    from tools.registry_v1262 import remediate_v1262 as R
    catalogue=C.load_verified_pmids()['by_pmid'];pmids=list(catalogue)[:2]
    row=C.build_record(**dict(arguments(),source_pmids=tuple(pmids),evidence_qualification=source_context()))
    for _ in range(4):
        R.preserve_source_citations(row,catalogue)
        assert row['evidence_pmids']==[]
        assert row['evidence_provenance']['source_pmids']==pmids
        assert [v['pmid'] for v in row['evidence_provenance']['sources']]==pmids
        assert row['evidence_level'] is None
    row['evidence_provenance'].pop('qualification')
    R.preserve_source_citations(row,catalogue)
    assert row['evidence_pmids']==[]
    assert row['evidence_provenance']['source_pmids']==pmids


def test_unknown_publication_and_corrupt_catalogue_fail_closed(tmp_path,monkeypatch):
    with pytest.raises(ValueError,match='absent'):
        C.build_record(**dict(arguments(),source_pmids=('999999999999',)))
    path=tmp_path/'catalogue.json';path.write_text('{}');monkeypatch.setattr(C,'PMIDS_PATH',path)
    with pytest.raises(ValueError,match='SHA-256'):C.load_verified_pmids()


def test_three_original_instruction_rest_corrections_are_preserved():
    import ast
    from tools.registry_v1262 import remediate_v1262 as R
    tree=ast.parse(Path(R.__file__).read_text(encoding='utf8'))
    main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
    assignment=next(n for n in main.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='rest_fix_map' for t in n.targets))
    mapping=ast.literal_eval(assignment.value)
    assert mapping=={'V1262_W16_096':60,'V1262_W16_520':60,'V1262_W20_299':90}
    loop=next(n for n in main.body if isinstance(n,ast.For) and ast.unparse(n.target)=='(idx_r, r)')
    block=next(n for n in loop.body if isinstance(n,ast.If) and ast.unparse(n.test)=='eid in rest_fix_map')
    import collections
    for eid,seconds in mapping.items():
        row=C.build_record(**arguments())
        env=dict(eid=eid,r=row,rest_fix_map=mapping,stats=collections.Counter())
        exec(compile(ast.Module(body=[block],type_ignores=[]),R.__file__,'exec'),env)
        R.rebuild_dosage_descriptions(row)
        assert row['dosage_ranges']['rest_sec']==seconds
        assert row['dosage_ranges']['rest_seconds']==seconds
        assert row['clinical_profile']['fitt_vp']['rest_sec']==seconds
        assert row['clinical_profile']['fitt_vp']['rest_seconds']==seconds
        assert f'rest {seconds} s' in row['clinical_profile']['fitt_vp']['dosage_descriptions']['en']


def test_catalogue_git_blob_and_windows_newlines_share_verified_parse(tmp_path,monkeypatch):
    import subprocess
    engine_root=Path(C.__file__).resolve().parents[2]
    repo_root=Path(subprocess.check_output(['git','rev-parse','--show-toplevel'],cwd=engine_root,text=True).strip())
    catalogue=engine_root/'uzcure-v4-engine/tools/registry_v1262/verified_v1262_pmids.json'
    git_path=catalogue.relative_to(repo_root).as_posix()
    blob=subprocess.check_output(['git','show','HEAD:'+git_path],cwd=repo_root)
    assert b'\r\n' not in blob
    parsed=[]
    for name,payload in [('git.json',blob),('windows.json',blob.replace(b'\n',b'\r\n'))]:
        path=tmp_path/name;path.write_bytes(payload);monkeypatch.setattr(C,'PMIDS_PATH',path)
        parsed.append(C.load_verified_pmids())
    assert parsed[0]==parsed[1]
    path.write_bytes(payload.replace(b'28570092',b'99999999',1))
    with pytest.raises(ValueError,match='SHA-256'):C.load_verified_pmids()


def test_generated_marker_is_dimension_only_in_actual_consumers():
    from types import SimpleNamespace
    from uzcure_v4 import dose,engine,core
    from uzcure_v4.prescription_authority import prescription_hold,withheld_dimensions
    row=C.build_record(**arguments())
    row['dosage_ranges'].update(heart_rate_max=110,workload_watts=20)
    row=dose.normalize_rows([row])[0]
    assert withheld_dimensions(row)==frozenset({'intensity_exertion'})
    assert prescription_hold(row) is None
    assert row['dose_v1']['intensity'] is None
    assert row['dose_v1']['sets']==[2,3]
    assert row['dose_v1']['reps']==[5,8]
    assert row['dose_v1']['hold_s']==[10,20]
    projected=core.registry_knowledge(row)['recorded_clinical_profile']['profile']
    assert 'remediation_audit' not in projected
    exercise=dict(exercise_id=row['exercise_id'],need_id='N1',note='',side='not_applicable',sets=2,reps=5,hold_seconds=10,duration_minutes=None,sessions_per_day=1,days_per_week=1,intensity=None)
    plan=dict(phases=[dict(name='case',goal='test',progression=dict(text='',source_ids=[],unsourced=True),exercises=[exercise])],statements=[],doctor_questions=[],needs_disposition=[],uncovered_needs=[])
    ctx=dict(by_need={'N1':[row['exercise_id']]},duration=None,evidence_ids=[],assess=dict(facts=[],restrictions=[],medications=[],care_needs=[],retrieval_needs=[dict(id='N1')]))
    issues,_=engine.check(plan,ctx,SimpleNamespace(by_id={row['exercise_id']:row}))
    assert not any(x.get('code')=='REGISTRY_SOURCE_HOLD' for x in issues)
    exercise['intensity']='Borg 8-10'
    issues,_=engine.check(plan,ctx,SimpleNamespace(by_id={row['exercise_id']:row}))
    assert any(x.get('code')=='REGISTRY_DIMENSION_HOLD' for x in issues),issues




def test_missing_repetitions_and_duration_preserve_only_recorded_quantities():
    from uzcure_v4 import dose
    from tools.registry_v1262 import remediate_v1262 as R
    row=C.build_record(**dict(arguments(),reps_range=None,duration_min_range=None))
    assert row['default_reps'] is None
    assert 'reps_min' not in row['dosage_ranges']
    assert 'duration_min' not in row['dosage_ranges']
    assert row['default_sets']=='2-3'
    assert row['default_hold']=='10-20 sec'
    assert row['clinical_profile']['fitt_vp']['time'] is None
    R.rebuild_dosage_descriptions(row)
    descriptions=row['clinical_profile']['fitt_vp']['dosage_descriptions']
    assert all('None' not in v and '8-12' not in v for v in descriptions.values())
    normalized=dose.normalize_rows([row])[0]['dose_v1']
    assert normalized['reps'] is None and normalized['duration_min'] is None
    assert normalized['sets']==[2,3] and normalized['hold_s']==[10,20]


def test_explicit_zero_hold_remains_recorded_no_hold():
    row=C.build_record(**dict(arguments(),hold_sec_range=(0,0)))
    assert row['dosage_ranges']['hold_min']==0
    assert row['dosage_ranges']['hold_max']==0
    assert row['dosage_ranges']['hold_seconds']==0


@pytest.mark.parametrize('mode',['catalogue_only','caller_assertion','high_risk'])
def test_caller_claims_never_approve_or_grade_new_records(mode):
    from tools.registry_v1262 import remediate_v1262 as R
    args=dict(arguments(),source_pmids=('40537150',),evidence_level='A')
    if mode!='catalogue_only':args['evidence_qualification']=dict(source_context(),source_locator='Fictitious appendix Z')
    if mode=='high_risk':args['safety_level']='high'
    row=C.build_record(**args)
    catalogue=C.load_verified_pmids()['by_pmid']
    assert 'Virtual reality for stroke rehabilitation' in catalogue['40537150']['title']
    for _ in range(2):
        assert row['approval_status']=='pending_review'
        assert row['governance_tier']=='REVIEW_REQUIRED'
        assert row['evidence_pmids']==[] and row['evidence_source'] is None
        assert row['evidence_level'] is None
        assert row['evidence_provenance']['recorded_evidence_level']=='A'
        assert row['evidence_provenance']['applicability_status']=='not_established'
        R.preserve_source_citations(row,catalogue)


def archived_bibliography_row():
    catalogue=C.load_verified_pmids()['by_pmid'];pmid='40537150'
    source=dict(catalogue[pmid],pmid=pmid,direct_applicability=False,
                permitted_use='bibliographic_reference_only',applicability_reason='recorded adjudication')
    return dict(exercise_id='ARCHIVE_CONTROL',approval_status='approved',governance_tier='AUTO_APPROVED',
                instructions={'en':'Preserve action'},clinical_profile={'recorded':'unchanged'},
                evidence_level='A',evidence_pmids=[],evidence_source=None,
                evidence_provenance={'pmids':[pmid],'sources':[source],
                    'withheld_direct_applicability_pmids':[pmid],
                    'historical_evidence_grade_disposition':{'recorded_evidence_level':'A'}})


def test_archived_references_annotations_and_workflow_survive_idempotently():
    from tools.registry_v1262 import remediate_v1262 as R
    row=archived_bibliography_row();original=copy.deepcopy(row)
    R.preserve_source_citations(row,C.load_verified_pmids()['by_pmid']);once=copy.deepcopy(row)
    for _ in range(2):
        R.preserve_source_citations(row,C.load_verified_pmids()['by_pmid'])
        assert row==once
    assert row['evidence_provenance']['sources']==original['evidence_provenance']['sources']
    assert row['evidence_provenance']['source_pmids']==original['evidence_provenance']['pmids']
    assert row['evidence_provenance']['pmids']==[]
    assert row['evidence_provenance']['recorded_evidence_level']=='A'
    for key in ('approval_status','governance_tier','instructions','clinical_profile'):
        assert row[key]==original[key]
    assert row['evidence_level'] is None and row['evidence_pmids']==[]


@pytest.mark.parametrize('kind',['null_provenance','non_list_sources','missing_pmid','unknown_pmid','conflicting_duplicate'])
def test_malformed_archived_bibliography_fails_before_mutation(kind):
    from tools.registry_v1262 import remediate_v1262 as R
    row=archived_bibliography_row();ep=row['evidence_provenance']
    if kind=='null_provenance':row['evidence_provenance']=None
    elif kind=='non_list_sources':ep['sources']='invalid'
    elif kind=='missing_pmid':ep['sources'][0].pop('pmid')
    elif kind=='unknown_pmid':ep['sources'][0]['pmid']='999999999999'
    else:ep['sources'].append(dict(ep['sources'][0],applicability_reason='conflicting adjudication'))
    original=copy.deepcopy(row)
    with pytest.raises(ValueError):R.preserve_source_citations(row,C.load_verified_pmids()['by_pmid'])
    assert row==original


def test_identical_duplicate_bibliography_is_deduplicated_without_annotation_loss():
    from tools.registry_v1262 import remediate_v1262 as R
    row=archived_bibliography_row();source=copy.deepcopy(row['evidence_provenance']['sources'][0])
    row['evidence_provenance']['sources'].append(copy.deepcopy(source))
    R.preserve_source_citations(row,C.load_verified_pmids()['by_pmid'])
    assert row['evidence_provenance']['sources']==[source]
    once=copy.deepcopy(row);R.preserve_source_citations(row,C.load_verified_pmids()['by_pmid']);assert row==once


def test_new_record_preserves_upstream_duplicate_alias_cleanup():
    row=C.build_record(**arguments())
    assert row['aliases']==[]
    assert row['canonical_name']=='Recorded task'
    assert all(row['display_name'].get(k) for k in ('en','ru','uz-Latn','uz-Cyrl'))
