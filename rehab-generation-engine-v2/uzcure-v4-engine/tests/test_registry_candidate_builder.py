"""Portable builder gates with tiny synthetic sources; no production registry dump."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tools.registry_corrections import build_candidate as cli
from tools.registry_corrections.pinned_lineage import METADATA_COLUMNS, V5_COLUMNS


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    root.mkdir(parents=True, exist_ok=True)
    row = dict(exercise_id='SYNTHETIC_A', version=1, canonical_name='Synthetic source task',
               is_active=True, approval_status='approved', specialty='synthetic',
               instructions={'en':'Keep the independently stated qualifier.'}, clinical_profile={},
               dosage_ranges={}, evidence_pmids=[], precautions=[], contraindications=[])
    paths = dict(registry_jsonl=root/'registry.jsonl', astra_json=root/'audit.json',
                 historical_csv=root/'clinical.csv', v5_csv=root/'v5.csv', expectations=root/'expected.json')
    paths['registry_jsonl'].write_text(json.dumps(row)+'\n', encoding='utf8')
    paths['astra_json'].write_text('{}', encoding='utf8')
    for key, columns in [('historical_csv',METADATA_COLUMNS),('v5_csv',V5_COLUMNS)]:
        stream=io.StringIO(newline='')
        writer=csv.DictWriter(stream,fieldnames=sorted(columns));writer.writeheader()
        writer.writerow({'ExerciseID':'SYNTHETIC_A'})
        paths[key].write_bytes(stream.getvalue().encode('utf8'))
    expected=dict(population_after=dict(total=1,active=1,offerable=1,active_pending_review=0,
                    inactive=0,active_verified_videos=0,specialties=1,min_offerable_per_specialty=1),
                  modified_rows_count=0,duplicates_safely_retired=0,duplicates_retained_active=0,
                  lineage_rows=dict(clinical_metadata=1,registry_v5=1,v5_only=0))
    paths['expectations'].write_text(json.dumps(expected),encoding='utf8')
    paths.update(revision_ledger_json=root/'ledger.json', remediation_scope_json=root/'scope.json', instruction_content_dir=root/'instructions')
    paths['instruction_content_dir'].mkdir()
    source={'exercise_id':row['exercise_id'], 'instructions':row['instructions'], 'source_resolution':'retain'}
    source_file=paths['instruction_content_dir']/'source.json'
    source_file.write_text(json.dumps({'records':[source]}))
    hashes={loc:hashlib.sha256(row['instructions'].get(loc,'').encode()).hexdigest() for loc in ('en','ru','uz-Latn','uz-Cyrl')}
    paths['revision_ledger_json'].write_text(json.dumps({'records':[dict(id=row['exercise_id'],status='no_adjudicated_retirement_in_this_ledger',file='source.json',file_sha256=sha(source_file),index=0,decision='retain',source_instruction_hashes=hashes,candidate_instruction_hashes=hashes)]}))
    from tools.registry_corrections.candidate import canonical_clinical_sha256
    paths['remediation_scope_json'].write_text(json.dumps({'eligible_before_sha256_by_id':{row['exercise_id']:canonical_clinical_sha256(row)}}))
    expected.update(remediated_scope_rows=1,passthrough_rows=0)
    paths['expectations'].write_text(json.dumps(expected),encoding='utf8')
    args=SimpleNamespace(**paths,out_dir=root/'output',registry_sha256=sha(paths['registry_jsonl']),
                         astra_sha256=sha(paths['astra_json']),historical_sha256=sha(paths['historical_csv']),
                         v5_sha256=sha(paths['v5_csv']),expectations_sha256=sha(paths['expectations']),revision_ledger_sha256=sha(paths['revision_ledger_json']),remediation_scope_sha256=sha(paths['remediation_scope_json']))
    return args


def invocation(args, optimized=False):
    command=[sys.executable,'-B']+(['-O'] if optimized else [])
    command += [str(Path(cli.__file__))]
    for key,value in vars(args).items():
        command += ['--'+key.replace('_','-'),str(value)]
    return command


def test_positive_and_relocation_are_byte_identical_without_source_paths(tmp_path):
    left=inputs(tmp_path/'one');right=inputs(tmp_path/'moved/deep/layout')
    assert cli.build(left)==cli.build(right)
    for name in ('candidate.jsonl','manifest.json','duplicates.json'):
        assert (left.out_dir/name).read_bytes()==(right.out_dir/name).read_bytes()
    manifest=(left.out_dir/'manifest.json').read_text(encoding='utf8')
    assert str(tmp_path) not in manifest
    row=json.loads((left.out_dir/'candidate.jsonl').read_text())
    assert row['instructions']=={'en':'Keep the independently stated qualifier.'}


@pytest.mark.parametrize('key',['registry_jsonl','astra_json','historical_csv','v5_csv','expectations'])
@pytest.mark.parametrize('failure',['missing','hash_mismatch'])
def test_missing_or_changed_inputs_fail_before_output(tmp_path,key,failure):
    args=inputs(tmp_path)
    path=getattr(args,key)
    if failure=='missing':path.unlink()
    else:path.write_bytes(b'corrupted input')
    before=set(tmp_path.iterdir())
    with pytest.raises((ValueError,OSError)):
        cli.build(args)
    assert set(tmp_path.iterdir())==before


@pytest.mark.parametrize('key,hash_key',[('registry_jsonl','registry_sha256'),('astra_json','astra_sha256')])
def test_hash_verified_malformed_json_rejected_without_output(tmp_path,key,hash_key):
    args=inputs(tmp_path);getattr(args,key).write_bytes(b'{broken')
    setattr(args,hash_key,sha(getattr(args,key)))
    with pytest.raises(ValueError):cli.build(args)
    assert not args.out_dir.exists()


def test_duplicate_registry_identity_cannot_be_hidden_by_dict_conversion(tmp_path):
    args=inputs(tmp_path)
    args.registry_jsonl.write_bytes(args.registry_jsonl.read_bytes()*2)
    args.registry_sha256=sha(args.registry_jsonl)
    with pytest.raises(ValueError,match='duplicate registry'):
        cli.build(args)
    assert not args.out_dir.exists()


def test_optimized_python_does_not_disable_release_expectations(tmp_path):
    args=inputs(tmp_path)
    expected=json.loads(args.expectations.read_text());expected['population_after']['total']=10539
    args.expectations.write_text(json.dumps(expected));args.expectations_sha256=sha(args.expectations)
    result=subprocess.run(invocation(args,optimized=True),capture_output=True,text=True)
    assert result.returncode!=0
    assert 'expectations do not match' in result.stderr
    assert not args.out_dir.exists()


def test_direct_cli_runs_without_original_source_tree(tmp_path):
    args=inputs(tmp_path/'data')
    # Relocate only the maintained package, not any historical scripts or task files.
    package=tmp_path/'isolated/tools/registry_corrections';package.parent.mkdir(parents=True)
    shutil.copytree(Path(cli.__file__).parent,package,ignore=shutil.ignore_patterns('__pycache__'))
    command=invocation(args);command[2]=str(package/'build_candidate.py')
    env=dict(os.environ,PYTHONPATH='',PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run(command,cwd=tmp_path,env=env,capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert args.out_dir.is_dir()


def test_no_overwrite_even_when_target_is_empty(tmp_path):
    args=inputs(tmp_path);args.out_dir.mkdir()
    with pytest.raises(ValueError,match='overwrite'):
        cli.build(args)
    assert list(args.out_dir.iterdir())==[]


def test_publish_race_preserves_other_publisher_and_cleans_private_temporary(tmp_path,monkeypatch):
    args=inputs(tmp_path)
    real=cli.publish_new_directory
    def competing(source,target):
        target.mkdir();(target/'winner').write_text('preserve')
        real(source,target)
    monkeypatch.setattr(cli,'publish_new_directory',competing)
    with pytest.raises(OSError):cli.build(args)
    assert (args.out_dir/'winner').read_text()=='preserve'
    assert not list(tmp_path.glob('.output-*'))


def test_same_verified_bytes_are_parsed_after_paths_change(tmp_path,monkeypatch):
    args=inputs(tmp_path)
    original=cli.read_pinned
    def replace_after_read(path,digest,role):
        result=original(path,digest,role)
        if role in ('registry','audit'):path.write_bytes(b'changed after verified read')
        return result
    monkeypatch.setattr(cli,'read_pinned',replace_after_read)
    result=cli.build(args)
    assert result['population_after']['total']==1


def test_declared_factory_context_is_transformed_without_raw_instruction_loss(tmp_path):
    args=inputs(tmp_path)
    row=json.loads(args.registry_jsonl.read_text())
    row['clinical_profile']={'fitt_vp':{'context_profiles':[{'phase':'acute','reps':5,'sets':2}]}}
    args.registry_jsonl.write_text(json.dumps(row));args.registry_sha256=sha(args.registry_jsonl)
    from tools.registry_corrections.candidate import canonical_clinical_sha256
    args.remediation_scope_json.write_text(json.dumps({'eligible_before_sha256_by_id':{row['exercise_id']:canonical_clinical_sha256(row)}}))
    args.remediation_scope_sha256=sha(args.remediation_scope_json)
    expected=json.loads(args.expectations.read_text());expected['modified_rows_count']=1
    args.expectations.write_text(json.dumps(expected));args.expectations_sha256=sha(args.expectations)
    cli.build(args)
    result=json.loads((args.out_dir/'candidate.jsonl').read_text())
    assert not result['clinical_profile']['fitt_vp'].get('context_profiles')
    assert 'context_profile_dosing' in result['clinical_profile']['withheld_numeric_authority']
    assert result['instructions']==row['instructions']


@pytest.mark.parametrize('field,value',[('is_active',False),('video_url','changed')])
def test_protected_workflow_mutation_refuses_publish(tmp_path,monkeypatch,field,value):
    from tools.registry_corrections import candidate
    args=inputs(tmp_path)
    original=candidate.reconcile_row_v13
    def fault(row,**kwargs):
        result=original(row,**kwargs);result[field]=value;return result
    monkeypatch.setattr(candidate,'reconcile_row_v13',fault)
    with pytest.raises(ValueError,match='protected column'):
        cli.build(args)
    assert not args.out_dir.exists()


def authorize_source_revision(args):
    """Build a pinned source retirement fixture with one retained safety guard."""
    from tools.registry_corrections.candidate import canonical_clinical_sha256
    row=json.loads(args.registry_jsonl.read_text())
    row['instructions']={loc:'Follow the current qualified source action.' for loc in ('en','ru','uz-Latn','uz-Cyrl')}
    row['precautions']=['Retired synthetic restriction.','Preserve independent safety guard.']
    args.registry_jsonl.write_text(json.dumps(row));args.registry_sha256=sha(args.registry_jsonl)
    source_file=args.instruction_content_dir/'source.json'
    source_file.write_text(json.dumps({'records':[dict(exercise_id=row['exercise_id'],instructions=row['instructions'],source_resolution='replace')]}))
    hashes={k:hashlib.sha256(v.encode()).hexdigest() for k,v in row['instructions'].items()}
    entry=dict(id=row['exercise_id'],status='source_qualified_replacement_required',file='source.json',file_sha256=sha(source_file),index=0,decision='replace',source_instruction_hashes=hashes,candidate_instruction_hashes=hashes,corrected_source_action='Follow the current qualified source action.',explicitly_retired_spans=['Retired synthetic restriction.'],serving_v1260_matches=[dict(path=['precautions',0],value='Retired synthetic restriction.',superseded_span='Retired synthetic restriction.')],retain_unaffected_current_guards={'precautions':['Preserve independent safety guard.'],'contraindications':[]})
    args.revision_ledger_json.write_text(json.dumps({'records':[entry]}));args.revision_ledger_sha256=sha(args.revision_ledger_json)
    args.remediation_scope_json.write_text(json.dumps({'eligible_before_sha256_by_id':{row['exercise_id']:canonical_clinical_sha256(row)}}));args.remediation_scope_sha256=sha(args.remediation_scope_json)
    exp=json.loads(args.expectations.read_text());exp['modified_rows_count']=1;args.expectations.write_text(json.dumps(exp));args.expectations_sha256=sha(args.expectations)
    return row


def test_authorized_revision_cli_preserves_independent_safety(tmp_path):
    args=inputs(tmp_path);authorize_source_revision(args)
    result=subprocess.run(invocation(args),capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    row=json.loads((args.out_dir/'candidate.jsonl').read_text())
    assert 'Preserve independent safety guard.' in row['precautions']
    assert 'Retired synthetic restriction.' not in row['precautions']


@pytest.mark.parametrize('failure',['en','ru','uz-Latn','uz-Cyrl','old_guard','source_file','ledger_hash','scope_hash','unknown_origin'])
def test_source_revision_actual_cli_fail_closed_before_publication(tmp_path,failure):
    args=inputs(tmp_path);row=authorize_source_revision(args)
    if failure in ('en','ru','uz-Latn','uz-Cyrl'):
        row['instructions'][failure]+=' Unadjudicated drift.'
    elif failure=='old_guard':row['precautions'][0]='Unexpected replacement restriction.'
    elif failure=='source_file':
        (args.instruction_content_dir/'source.json').write_text('{}')
    elif failure=='ledger_hash':args.revision_ledger_sha256='0'*64
    elif failure=='scope_hash':args.remediation_scope_sha256='0'*64
    elif failure=='unknown_origin':row['exercise_id']='UNKNOWN_ORIGIN'
    if failure in ('en','ru','uz-Latn','uz-Cyrl','old_guard','unknown_origin'):
        args.registry_jsonl.write_text(json.dumps(row));args.registry_sha256=sha(args.registry_jsonl)
    before=set(tmp_path.iterdir())
    result=subprocess.run(invocation(args),capture_output=True,text=True)
    assert result.returncode!=0
    assert 'SourceRevisionInputError' in result.stderr or 'ScopeInputError' in result.stderr
    assert set(tmp_path.iterdir())==before
    assert not args.out_dir.exists()


def test_explicit_new_source_passthrough_is_exact_and_not_clinically_cleared(tmp_path):
    args=inputs(tmp_path)
    original=json.loads(args.registry_jsonl.read_text())
    added=dict(exercise_id='NEW_SOURCE',is_active=True,approval_status='pending_review',specialty='synthetic',source_registry='separate_audited_origin',updated_by='separate_writer',clinical_profile={'fitt_vp':{'context_profiles':[{'sets':2,'reps':7}]}},instructions={'en':'Keep exact new lineage.'})
    args.registry_jsonl.write_text(json.dumps(original)+'\n'+json.dumps(added)+'\n');args.registry_sha256=sha(args.registry_jsonl)
    scope=json.loads(args.remediation_scope_json.read_text());scope.update(passthrough_source_registries=['separate_audited_origin'],passthrough_updated_by=['separate_writer']);args.remediation_scope_json.write_text(json.dumps(scope));args.remediation_scope_sha256=sha(args.remediation_scope_json)
    expected=json.loads(args.expectations.read_text());expected['population_after'].update(total=2,active=2,active_pending_review=1);expected['passthrough_rows']=1;args.expectations.write_text(json.dumps(expected));args.expectations_sha256=sha(args.expectations)
    cli.build(args)
    after=[json.loads(x) for x in (args.out_dir/'candidate.jsonl').read_text().splitlines()]
    assert after[1]==added
    assert json.loads((args.out_dir/'manifest.json').read_text())['passthrough_clinical_validation_claimed'] is False


@pytest.mark.parametrize('key',['revision_ledger_json','remediation_scope_json'])
@pytest.mark.parametrize('failure',['missing','hash_mismatch'])
def test_new_pinned_inputs_fail_before_output(tmp_path,key,failure):
    args=inputs(tmp_path);path=getattr(args,key)
    if failure=='missing':path.unlink()
    else:path.write_bytes(b'changed')
    with pytest.raises(RuntimeError):cli.build(args)
    assert not args.out_dir.exists()
