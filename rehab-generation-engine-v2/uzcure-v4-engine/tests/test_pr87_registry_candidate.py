"""Pinned correction ledgers must fail before the portable CLI publishes data."""
import hashlib
import json
import subprocess

import pytest

from test_registry_candidate_builder import inputs, invocation, sha
from tools.registry_corrections.pr87_remediation import canonical_full_row_sha256


def pr87_inputs(root):
    args = inputs(root)
    old = json.loads(args.registry_jsonl.read_text())
    row = dict(old, exercise_id='SOURCE_BOUND_NEW_TASK', source_registry='new_source',
               updated_by='source_import', clinical_profile={'fitt_vp': {'time': '4-12 min'}})
    args.registry_jsonl.write_text(json.dumps(old)+'\n'+json.dumps(row)+'\n')
    args.registry_sha256 = sha(args.registry_jsonl)
    scope = json.loads(args.remediation_scope_json.read_text())
    scope.update(passthrough_source_registries=['new_source'], passthrough_updated_by=['source_import'])
    args.remediation_scope_json.write_text(json.dumps(scope))
    args.remediation_scope_sha256 = sha(args.remediation_scope_json)
    correction = dict(id=row['exercise_id'], before_sha256=canonical_full_row_sha256(row),
                      source={'sets_range':[2,3], 'duration_min_range':None},
                      content_hashes={'en': hashlib.sha256(row['instructions']['en'].encode()).hexdigest()},
                      edits=[dict(kind='drop_generated_time', path=['clinical_profile','fitt_vp','time'],
                                  before='4-12 min', after=None)])
    for name, suffix, data in [('correction','jsonl',json.dumps(correction)+'\n'),
                               ('hold','jsonl',''), ('evidence','json','{"records":[]}')]:
        path = root/(name+'.'+suffix)
        path.write_text(data)
        setattr(args, 'pr87_'+name+'_'+suffix, path)
        setattr(args, 'pr87_'+name+'_sha256', sha(path))
    expected = json.loads(args.expectations.read_text())
    expected['population_after'].update(total=2, active=2, offerable=2, min_offerable_per_specialty=2)
    expected.update(passthrough_rows=1, modified_rows_count=1,
                    pr87_remediation_counts={'pr87_remediated':1,'time_dropped':1})
    args.expectations.write_text(json.dumps(expected))
    args.expectations_sha256 = sha(args.expectations)
    return args


def run(args):
    return subprocess.run(invocation(args), capture_output=True, text=True)


def test_explicit_new_ledger_corrects_only_authorized_source_quantity(tmp_path):
    args = pr87_inputs(tmp_path)
    before = [json.loads(s) for s in args.registry_jsonl.read_text().splitlines()]
    result = run(args)
    assert result.returncode == 0, result.stderr
    after = [json.loads(s) for s in (args.out_dir/'candidate.jsonl').read_text().splitlines()]
    assert after[0] == before[0]
    assert after[1]['clinical_profile']['fitt_vp']['time'] is None
    assert after[1]['instructions'] == before[1]['instructions']
    assert after[1]['approval_status'] == before[1]['approval_status']
    manifest = json.loads((args.out_dir/'manifest.json').read_text())
    assert manifest['pr87_remediation_counts'] == {'pr87_remediated':1,'time_dropped':1}
    assert manifest['full_registry_clinical_validation_claimed'] is False


@pytest.mark.parametrize('failure', ['locale_drift','value_drift','ledger_hash','missing_bundle','counts'])
def test_new_source_failures_publish_nothing_even_with_updated_capture_hash(tmp_path, failure):
    args = pr87_inputs(tmp_path)
    if failure in ('locale_drift','value_drift'):
        rows = [json.loads(s) for s in args.registry_jsonl.read_text().splitlines()]
        if failure == 'locale_drift':
            rows[1]['instructions']['en'] = 'Changed source instruction'
        else:
            rows[1]['clinical_profile']['fitt_vp']['time'] = '2-6 min'
        args.registry_jsonl.write_text(''.join(json.dumps(r)+'\n' for r in rows))
        args.registry_sha256 = sha(args.registry_jsonl)
    elif failure == 'ledger_hash':
        args.pr87_correction_jsonl.write_text('{}\n')
    elif failure == 'missing_bundle':
        del args.pr87_hold_sha256
    else:
        expected = json.loads(args.expectations.read_text())
        expected['pr87_remediation_counts']['time_dropped'] = 2
        args.expectations.write_text(json.dumps(expected))
        args.expectations_sha256 = sha(args.expectations)
    result = run(args)
    assert result.returncode != 0
    assert not args.out_dir.exists()
    assert not list(tmp_path.glob('.output-*'))


@pytest.mark.parametrize('failure', ['unknown_kind','wrong_path','wrong_time_value','recorded_duration','unknown_flag','duplicate_path','orphan_correction','orphan_hold','old_scope_identity'])
def test_closed_ledger_semantics_and_complete_coverage_with_recomputed_pins(tmp_path,failure):
    args=pr87_inputs(tmp_path)
    corr=json.loads(args.pr87_correction_jsonl.read_text())
    if failure=='unknown_kind':corr['edits'][0]['kind']='UNRECOGNIZED_RULE'
    elif failure=='wrong_path':
        row=json.loads(args.registry_jsonl.read_text().splitlines()[1])
        corr['edits'][0].update(path=['instructions','en'],before=row['instructions']['en'],after=None)
    elif failure=='wrong_time_value':corr['edits'][0]['before']='2-6 min'
    elif failure=='recorded_duration':corr['source']['duration_min_range']=[4,12]
    elif failure=='unknown_flag':corr['clinical_review']=['unrecognized_clinical_decision']
    elif failure=='duplicate_path':corr['edits']*=2
    extra=[]
    if failure in ('orphan_correction','old_scope_identity'):
        extra=[dict(corr,id='MISSING_ID' if failure=='orphan_correction' else 'SYNTHETIC_A')]
    args.pr87_correction_jsonl.write_text(''.join(json.dumps(r)+'\n' for r in [corr]+extra))
    args.pr87_correction_sha256=sha(args.pr87_correction_jsonl)
    if failure=='orphan_hold':
        args.pr87_hold_jsonl.write_text(json.dumps(dict(id='MISSING_ID',before_sha256='0'*64,disposition='conflicting_explicit_actions_no_automatic_maneuver_selection'))+'\n')
        args.pr87_hold_sha256=sha(args.pr87_hold_jsonl)
    result=run(args)
    assert result.returncode!=0
    assert 'PR87RemediationInputError' in result.stderr,result.stderr
    assert not args.out_dir.exists()
    assert not list(tmp_path.glob('.output-*'))


def test_existing_output_cannot_be_replaced_with_pr87_bundle(tmp_path):
    args=pr87_inputs(tmp_path);args.out_dir.mkdir();sentinel=args.out_dir/'keep';sentinel.write_text('keep')
    result=run(args)
    assert result.returncode!=0
    assert sentinel.read_text()=='keep'


def test_rest_clause_validation_cannot_change_unrelated_prose(tmp_path):
    args=pr87_inputs(tmp_path)
    rows=[json.loads(s) for s in args.registry_jsonl.read_text().splitlines()]
    row=rows[1];raw_rest=30;source_id='original_constructor_identity'
    generated=max(15,raw_rest+int(hashlib.md5(source_id.encode()).hexdigest()[:6],16)%4*5)
    row['dosage_ranges']={'rest_sec':generated,'rest_seconds':generated}
    fitt=row['clinical_profile']['fitt_vp'];fitt.update(rest_sec=generated,rest_seconds=generated,dosage_descriptions={})
    edits=[]
    for prefix in (['dosage_ranges'],['clinical_profile','fitt_vp']):
        for key in ('rest_sec','rest_seconds'):
            edits.append(dict(kind='restore_rest',path=prefix+[key],before=generated,after=raw_rest))
    for loc,label,unit in [('en','rest','s'),('ru','отдых','с'),('uz-Latn','dam','s'),('uz-Cyrl','дам','s')]:
        before=f'Recorded action; {label} {generated} {unit}; preserve safety.'
        after=before.replace(f'{generated} {unit}',f'{raw_rest} {unit}')
        fitt['dosage_descriptions'][loc]=before
        edits.append(dict(kind='restore_rest',path=['clinical_profile','fitt_vp','dosage_descriptions',loc],before=before,after=after))
    corr=json.loads(args.pr87_correction_jsonl.read_text());corr.update(before_sha256=canonical_full_row_sha256(row),source={'exercise_id':source_id,'rest_sec':raw_rest},edits=edits)
    args.registry_jsonl.write_text(''.join(json.dumps(r)+'\n' for r in rows));args.registry_sha256=sha(args.registry_jsonl)
    expected=json.loads(args.expectations.read_text());expected['pr87_remediation_counts']={'pr87_remediated':1,'rest_restored':1};args.expectations.write_text(json.dumps(expected));args.expectations_sha256=sha(args.expectations)
    args.pr87_correction_jsonl.write_text(json.dumps(corr)+'\n');args.pr87_correction_sha256=sha(args.pr87_correction_jsonl)
    result=run(args);assert result.returncode==0,result.stderr
    # Same pinning procedure cannot authorize an unrecognized instruction edit
    # hidden inside a legitimate localized rest replacement.
    corr['edits'][-1]['after']=corr['edits'][-1]['after'].replace('preserve safety','remove safety')
    args.pr87_correction_jsonl.write_text(json.dumps(corr)+'\n');args.pr87_correction_sha256=sha(args.pr87_correction_jsonl);args.out_dir=tmp_path/'rejected'
    result=run(args);assert result.returncode!=0
    assert 'PR87RemediationInputError' in result.stderr
    assert not args.out_dir.exists()


@pytest.mark.parametrize('failure',['orphan_evidence','unknown_permitted_use','duplicate_pmid','missing_pmid','non_null_time','non_null_hold','uncorroborated_hold'])
def test_additional_neon_contract_cases_fail_in_actual_cli(tmp_path,failure):
    args=pr87_inputs(tmp_path)
    rows=[json.loads(x) for x in args.registry_jsonl.read_text().splitlines()];row=rows[1]
    row['evidence_pmids']=['34391661'];row['evidence_provenance']={'sources':[{'pmid':'34391661','journal':'Source','year':2022}]}
    row['dosage_ranges']={'hold_min':5,'hold_max':10,'hold_seconds':10}
    args.registry_jsonl.write_text(''.join(json.dumps(x)+'\n' for x in rows));args.registry_sha256=sha(args.registry_jsonl)
    corr=json.loads(args.pr87_correction_jsonl.read_text());corr['before_sha256']=canonical_full_row_sha256(row)
    if failure=='non_null_time':corr['edits'][0]['after']='999 min'
    if failure in ('non_null_hold','uncorroborated_hold'):
        corr['source']['hold_sec_range']=[5,10] if failure=='non_null_hold' else [8,10]
        corr['edits']=[dict(kind='redundant_upper_bound_scalar',path=['dosage_ranges','hold_seconds'],before=10,after=99 if failure=='non_null_hold' else None)]
    args.pr87_correction_jsonl.write_text(json.dumps(corr)+'\n');args.pr87_correction_sha256=sha(args.pr87_correction_jsonl)
    if failure in ('orphan_evidence','unknown_permitted_use','duplicate_pmid','missing_pmid'):
        rec=dict(id='MISSING_ROW' if failure=='orphan_evidence' else row['exercise_id'],pmid='99999999' if failure=='missing_pmid' else '34391661',row_sha256=canonical_full_row_sha256(row),permitted_use='invalid' if failure=='unknown_permitted_use' else 'literature_metadata_only_without_claim_of_direct_support_for_male_intervention_or_dose',reason='independently recorded source limitation')
        args.pr87_evidence_json.write_text(json.dumps({'records':[rec,rec] if failure=='duplicate_pmid' else [rec]}));args.pr87_evidence_sha256=sha(args.pr87_evidence_json)
    result=run(args)
    assert result.returncode!=0
    assert 'PR87RemediationInputError' in result.stderr,result.stderr
    assert not args.out_dir.exists()
