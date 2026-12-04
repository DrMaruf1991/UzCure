"""Per-clinic registrations of registry videos (v1208): policy SQL frozen at this revision.

Uses the exact v1202 frozen permission contexts (never current app code). A
clinic's own registration is read only under that clinic's verified catalogue
principal or its own job consumer, and inserted only by its verified catalogue
principal as itself. No UPDATE/DELETE policy.
"""
from pathlib import Path
import importlib.util

_path = Path(__file__).with_name('permission_catalogue_read_20261008.py')
_spec = importlib.util.spec_from_file_location('_media_registration_frozen_contexts_v1208', _path)
_contexts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_contexts)
ACTOR, CATALOGUE, CLINIC, CONSUMER = _contexts.ACTOR, _contexts.CATALOGUE, _contexts.CLINIC, _contexts.CONSUMER

REGISTRATION_TABLE = 'exercise_media_registrations'


def registration_policy_sql():
    table = REGISTRATION_TABLE
    own = f'({table}.clinic_id={CLINIC})'
    read = f'{own} AND (({CONSUMER}) OR ({CATALOGUE}))'
    insert = f'{own} AND ({CATALOGUE}) AND {ACTOR} IS NOT NULL AND created_by={ACTOR}'
    return [
        f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY',
        f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY',
        f'DROP POLICY IF EXISTS media_registration_read ON {table}',
        f'DROP POLICY IF EXISTS media_registration_insert ON {table}',
        f'CREATE POLICY media_registration_read ON {table} FOR SELECT USING ({read})',
        f'CREATE POLICY media_registration_insert ON {table} FOR INSERT WITH CHECK ({insert})',
    ]
