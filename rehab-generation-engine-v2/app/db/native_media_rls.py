"""Native identity access uses the existing authenticated permission contexts.

These policies admit immutable object metadata, never clinical approval or byte
delivery. Current source rights and exact plan bindings are evaluated again by
the repository before use and before each emitted native chunk.
"""
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.db.source_permission_rls import (
    ACTOR, ATTEMPT, CATALOGUE, CLINIC, CONSUMER, JOB, READ_ASSET, RECIPIENT, WORKER,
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


# ── per-clinic registrations of registry videos (v1208) ──────────────────────
# A clinic's own clinic-scoped object for one registry row. Read only by that
# clinic's verified catalogue principal or its own job consumer; written only by
# its verified catalogue principal as itself. No UPDATE/DELETE policy: under
# FORCE RLS a registration is never rewritten to another clinic's object.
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


def apply_media_registration_policies(bind):
    if bind.dialect.name != 'postgresql':
        return []
    applied = []

    def run(connection):
        exists = connection.execute(text('SELECT to_regclass(:table)'), {'table': REGISTRATION_TABLE}).scalar()
        if exists is None:
            return
        for statement in registration_policy_sql():
            connection.execute(text(statement))
        applied.append(REGISTRATION_TABLE)

    if isinstance(bind, Engine):
        with bind.begin() as connection:
            run(connection)
    else:
        run(bind)
    return applied
