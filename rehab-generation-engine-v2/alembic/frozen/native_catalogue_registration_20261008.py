"""Native identity access, plus the controlled catalogue registration insert (v1206).

Frozen copy of native_media_access_20261008 (v1204) with one added policy:
native_identity_catalogue_insert lets the verified clinic catalogue principal
(the same CATALOGUE predicate that admits catalogue reads) register a managed
object it created itself (created_by = actor, no worker claim), in its clinic
or the public source scope. It confers no read, no rights and no clinical
review; the registration unit of work evaluates current source rights first.
"""
from sqlalchemy import text
from sqlalchemy.engine import Engine

# Reuse the exact v1202 frozen permission contexts, never current app code.
from pathlib import Path
import importlib.util
_path = Path(__file__).with_name('permission_catalogue_read_20261008.py')
_spec = importlib.util.spec_from_file_location('_native_frozen_permission_contexts_v1206', _path)
_contexts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_contexts)
ACTOR, ATTEMPT, CATALOGUE, CLINIC, CONSUMER, JOB, READ_ASSET, RECIPIENT, WORKER = (
    _contexts.ACTOR, _contexts.ATTEMPT, _contexts.CATALOGUE, _contexts.CLINIC,
    _contexts.CONSUMER, _contexts.JOB, _contexts.READ_ASSET, _contexts.RECIPIENT, _contexts.WORKER,
)

TABLE = 'managed_media_objects'


def policy_sql():
    scope = f'({TABLE}.clinic_id IS NULL OR {TABLE}.clinic_id={CLINIC})'
    recipient = f"""({RECIPIENT}) AND EXISTS (
        SELECT 1 FROM plan_generation_media nm WHERE nm.id={READ_ASSET}
        AND nm.job_id={JOB} AND nm.clinic_id={CLINIC}
        AND nm.storage_kind='native' AND nm.managed_object_id={TABLE}.id)"""
    read = f'({scope}) AND (({CONSUMER}) OR ({CATALOGUE}) OR ({recipient}))'
    insert = f"""({scope}) AND ({CONSUMER}) AND (
        ({ACTOR} IS NOT NULL AND created_by={ACTOR} AND worker_id IS NULL AND worker_attempt IS NULL)
        OR ({ACTOR} IS NULL AND created_by IS NULL AND worker_id={WORKER} AND worker_attempt={ATTEMPT}))"""
    catalogue_insert = f"""({scope}) AND ({CATALOGUE}) AND {ACTOR} IS NOT NULL
        AND created_by={ACTOR} AND worker_id IS NULL AND worker_attempt IS NULL"""
    return [
        f'ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY',
        f'ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY',
        f'DROP POLICY IF EXISTS native_identity_read ON {TABLE}',
        f'DROP POLICY IF EXISTS native_identity_insert ON {TABLE}',
        f'DROP POLICY IF EXISTS native_identity_catalogue_insert ON {TABLE}',
        f'CREATE POLICY native_identity_read ON {TABLE} FOR SELECT USING ({read})',
        f'CREATE POLICY native_identity_insert ON {TABLE} FOR INSERT WITH CHECK ({insert})',
        f'CREATE POLICY native_identity_catalogue_insert ON {TABLE} FOR INSERT WITH CHECK ({catalogue_insert})',
    ]


def apply_native_media_policies(bind):
    if bind.dialect.name != 'postgresql':
        return []
    applied = []

    def run(connection):
        if connection.execute(text('SELECT to_regclass(:table)'), {'table': TABLE}).scalar() is None:
            return
        for statement in policy_sql():
            connection.execute(text(statement))
        applied.append(TABLE)

    if isinstance(bind, Engine):
        with bind.begin() as connection:
            run(connection)
    else:
        run(bind)
    return applied


def drop_native_media_policies(bind):
    if bind.dialect.name != 'postgresql':
        return []
    dropped = []

    def run(connection):
        if connection.execute(text('SELECT to_regclass(:table)'), {'table': TABLE}).scalar() is None:
            return
        for suffix in ('read', 'insert', 'catalogue_insert'):
            connection.execute(text(f'DROP POLICY IF EXISTS native_identity_{suffix} ON {TABLE}'))
        dropped.append(TABLE)

    if isinstance(bind, Engine):
        with bind.begin() as connection:
            run(connection)
    else:
        run(bind)
    return dropped
