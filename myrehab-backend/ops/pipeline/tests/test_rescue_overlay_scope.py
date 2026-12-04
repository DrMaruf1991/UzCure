"""Execute the root validator's actual rescue path and exact-inventory guards."""
import ast
import json
from pathlib import Path
import textwrap
import pytest

ROOT=Path(__file__).resolve().parents[3]
SCRIPT=ROOT/'ops/pipeline/myrehab-deploy-prod-release.sh'
TEMPLATE=ROOT/'ops/releases/prod-release-template.json'
BOOTSTRAP='app/scripts/provision_canonical_registry.py'


def validate(paths, required=None):
    raw=SCRIPT.read_text(encoding='utf8')
    assignment=ast.parse(raw[raw.index('expected_specs = {'):raw.index('\ndef render_exact_dockerfile')]).body[0]
    rescue=next(value for key,value in zip(assignment.value.keys,assignment.value.values) if key.value=='backend-rescue')
    wanted={'allowed_prefixes','allowed_paths','exact_file_set'}
    fields=ast.Dict(keys=[k for k in rescue.keys if k.value in wanted],
                    values=[v for k,v in zip(rescue.keys,rescue.values) if k.value in wanted])
    manifest=json.loads(TEMPLATE.read_text(encoding='utf8'))
    if required is not None:manifest['alembic']['required_rescue_files']=required
    sp=eval(compile(ast.fix_missing_locations(ast.Expression(fields)),str(SCRIPT),'eval'),{'manifest':manifest})
    guard=textwrap.dedent(raw[raw.index('            if ".." in rel.split'):raw.index('            raw = fp.read_bytes()')])
    exact=textwrap.dedent(raw[raw.index('    if sp["exact_file_set"] is not None'):raw.index('    # CRITICAL: Compute ACTUAL')])
    for rel in paths:exec(compile(guard,str(SCRIPT),'exec'),{'rel':rel,'sp':sp,'cname':'backend-rescue'})
    exec(compile(exact,str(SCRIPT),'exec'),{'file_hashes':dict.fromkeys(paths,'fixture'),'sp':sp,'cname':'backend-rescue'})


def required():return json.loads(TEMPLATE.read_text(encoding='utf8'))['alembic']['required_rescue_files']


def test_actual_five_file_committed_rescue_contract_passes():
    assert len(required())==5 and BOOTSTRAP in required()
    validate(required())


@pytest.mark.parametrize('path',['app/scripts/other.py',BOOTSTRAP+'.backup','app/services/arbitrary.py','app/scripts/../provision_canonical_registry.py'])
def test_no_other_app_path_is_admitted_even_if_declared_required(path):
    paths=[p for p in required() if p!=BOOTSTRAP]+[path]
    with pytest.raises(SystemExit,match='disallowed overlay path'):validate(paths,paths)


def test_missing_bootstrap_rejected_by_exact_inventory():
    with pytest.raises(SystemExit,match='file set mismatch'):validate([p for p in required() if p!=BOOTSTRAP])


def test_unrequired_bootstrap_not_admitted():
    with pytest.raises(SystemExit):validate(required(),[p for p in required() if p!=BOOTSTRAP])
