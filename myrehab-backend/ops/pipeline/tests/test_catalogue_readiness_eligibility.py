"""Execute the actual pure startup readiness function without starting services."""
import ast
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / 'app/scripts/provision_canonical_registry.py'
LOCALES = ('en', 'ru', 'uz-Latn', 'uz-Cyrl')


def inspect(rows, source):
    tree = ast.parse(SOURCE.read_text(encoding='utf8'))
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'inspect_readiness')
    scope = {'LOCALES': LOCALES, 'CATALOGUE_SHA256': 'fixture'}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(SOURCE), 'exec'), scope)
    return scope['inspect_readiness'](rows, source)


def row(eid, status='approved', active=True):
    return SimpleNamespace(exercise_id=eid, approval_status=status, is_active=active,
                           display_name={k:'name' for k in LOCALES}, instructions={k:'text' for k in LOCALES})


@pytest.mark.parametrize('status', ['pending_review','rejected'])
def test_nonofferable_active_rows_are_retained_without_blocking_service(status):
    rows=[row('approved'),row('unoffered',status)]
    rows[1].instructions=None
    before=deepcopy(rows)
    result=inspect(rows,[{'ExerciseID':r.exercise_id} for r in rows])
    assert result['catalogue_ready'] and result['active_approved']==1 and result['quarantined']==1
    assert rows==before


@pytest.mark.parametrize('status', [None,'','unknown','APPROVED'])
def test_unknown_active_status_still_fails(status):
    rows=[row('a'),row('b',status)]
    assert not inspect(rows,[{'ExerciseID':r.exercise_id} for r in rows])['catalogue_ready']


def test_missing_identity_still_fails():
    assert not inspect([row('a')],[{'ExerciseID':'a'},{'ExerciseID':'missing'}])['catalogue_ready']


@pytest.mark.parametrize('status', ['pending_review','rejected'])
def test_no_approved_catalogue_still_fails(status):
    assert not inspect([row('a',status)],[{'ExerciseID':'a'}])['catalogue_ready']


@pytest.mark.parametrize('field', ['instructions','display_name'])
def test_approved_text_guard_is_retained(field):
    r=row('a');setattr(r,field,{'en':'one locale only'})
    assert not inspect([r],[{'ExerciseID':'a'}])['catalogue_ready']
