"""Strict permission-specific policies, independent of generic system bypass.

GUCs are bound only by the trusted repository after authenticated actor/current
job validation. They are not credentials for arbitrary SQL clients. No HTTP
surface accepts them. Existing tenant/mobile policies are deliberately unchanged.
"""

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLES = (
    "source_permission_resources",
    "source_permission_grants",
    "source_permission_revisions",
    "source_permission_events",
    "source_permission_usage",
    "source_permission_dependencies",
)
IMMUTABLE = tuple(t for t in TABLES if t != "source_permission_grants")

ACTOR = "NULLIF(current_setting('app.source_permission_actor', true), '')::integer"
CLINIC = "NULLIF(current_setting('app.source_permission_clinic', true), '')::integer"
JOB = "NULLIF(current_setting('app.source_permission_job', true), '')"
WORKER = "NULLIF(current_setting('app.source_permission_worker', true), '')"
ATTEMPT = "NULLIF(current_setting('app.source_permission_attempt', true), '')::integer"
ADMIN = f"EXISTS (SELECT 1 FROM users a WHERE a.id={ACTOR} AND a.is_active AND a.role='admin')"
DOCTOR = f"EXISTS (SELECT 1 FROM users a WHERE a.id={ACTOR} AND a.is_active AND a.role='doctor' AND a.id=j.doctor_id)"
# Keep the lease boundary identical to jobs.identity.HEARTBEAT_STALE_SECONDS.
# It is frozen into the migration; a later policy migration must change it if
# the worker lease protocol changes.
LIVE_WORKER = f"""({ACTOR} IS NULL AND {WORKER} IS NOT NULL AND j.worker_id={WORKER}
    AND j.attempt_count={ATTEMPT} AND j.status='running'
    AND j.heartbeat_at > clock_timestamp() - interval '40 seconds'
    AND j.heartbeat_at <= clock_timestamp())"""
CONSUMER = f"""EXISTS (SELECT 1 FROM plan_generation_jobs j
    LEFT JOIN patients p ON p.id=j.patient_id AND p.clinic_id=j.clinic_id
    WHERE j.id={JOB} AND j.clinic_id={CLINIC}
    AND (j.patient_id IS NULL OR (p.id IS NOT NULL AND p.source_permission_erased_at IS NULL))
    AND ({DOCTOR} OR {LIVE_WORKER}))"""


READ_ASSET = "NULLIF(current_setting('app.source_permission_read_asset', true), '')"
CATALOGUE = f"""current_setting('app.source_permission_catalogue', true)='read'
    AND {JOB} IS NULL AND {WORKER} IS NULL AND {ATTEMPT} IS NULL AND {READ_ASSET} IS NULL
    AND EXISTS (SELECT 1 FROM users a
        JOIN doctors d ON d.user_id=a.id AND d.is_verified
        JOIN doctor_clinic_memberships cm ON cm.doctor_user_id=a.id
        JOIN clinics c ON c.id=cm.clinic_id AND c.is_active
        WHERE a.id={ACTOR} AND a.is_active AND a.role='doctor'
        AND cm.clinic_id={CLINIC} AND cm.status='active' AND cm.left_at IS NULL)"""


def _catalogue_snapshot(table):
    # A clinic reviewer has no patient relationship. Patient/job/exercise grant
    # snapshots are inapplicable and must not become visible through this mode.
    return " AND ".join(
        f"(CAST({table}.snapshot AS jsonb) #>> '{{scope,context,{field}}}') IS NULL"
        for field in ("patient_id", "job_id", "plan_revision", "exercise_fingerprint")
    )


# A read marker is not a relationship. Recheck the actual actor, clinic,
# patient and published asset in the database. These branches mirror the
# central clinical relationship guard; they never participate in INSERT.
RECIPIENT = f"""EXISTS (
    SELECT 1 FROM plan_generation_jobs j
    JOIN patients p ON p.id=j.patient_id AND p.clinic_id=j.clinic_id
    JOIN users a ON a.id={ACTOR} AND a.is_active
    JOIN plan_generation_media m ON m.id={READ_ASSET} AND m.job_id=j.id
        AND m.patient_id=p.id AND m.clinic_id=p.clinic_id AND m.confirmed_at IS NOT NULL
    JOIN rehab_plans rp ON rp.id=j.plan_id AND rp.patient_id=p.id AND rp.clinic_id=p.clinic_id
        AND rp.is_approved AND rp.status IN ('delivered','active','paused','completed','expired')
    JOIN plan_exercises pe ON pe.plan_id=rp.id AND pe.clinic_id=rp.clinic_id
    WHERE j.id={JOB} AND j.clinic_id={CLINIC} AND p.source_permission_erased_at IS NULL
    AND right(pe.video_url, length('/api/plans/jobs/'||j.id||'/media/'||m.id||'/content'))
        = '/api/plans/jobs/'||j.id||'/media/'||m.id||'/content'
    AND (
        (a.role='patient' AND p.user_id=a.id)
        OR (a.role='doctor' AND EXISTS (SELECT 1 FROM doctor_patient dp
            WHERE dp.doctor_id=a.id AND dp.patient_id=p.id AND dp.clinic_id=p.clinic_id
            AND dp.status='active' AND dp.episode_ended_at IS NULL))
        OR (a.role='caregiver' AND EXISTS (SELECT 1 FROM caregiver_links cl
            WHERE cl.caregiver_user_id=a.id AND cl.patient_id=p.id
            AND cl.is_active AND cl.accepted_at IS NOT NULL AND cl.can_view_exercises))
        OR (a.role='clinic_admin' AND EXISTS (SELECT 1 FROM doctor_clinic_memberships cm
            WHERE cm.doctor_user_id=a.id AND cm.clinic_id=p.clinic_id
            AND cm.status='active' AND cm.left_at IS NULL))
        OR (a.role='nurse' AND EXISTS (SELECT 1 FROM nurse_visits nv
            WHERE nv.assigned_nurse_user_id=a.id AND nv.patient_id=p.id))
        OR (a.role IN ('nurse','gp') AND EXISTS (
            SELECT 1 FROM territorial_assignments ta JOIN care_organization_members om
                ON om.organization_id=ta.organization_id AND om.user_id=a.id
            WHERE ta.patient_id=p.id AND ta.status='active' AND om.is_active
            AND om.member_role=CASE WHEN a.role='nurse' THEN 'patronage_nurse' ELSE 'gp' END
            AND (om.effective_from IS NULL OR om.effective_from<=clock_timestamp())
            AND (om.effective_to IS NULL OR om.effective_to>clock_timestamp())))
))"""


def policy_sql(table):
    if table not in TABLES:
        raise ValueError("Unknown permission table")
    visible = (
        f"({ADMIN}) OR (({CONSUMER}) AND ({table}.clinic_id IS NULL OR {table}.clinic_id={CLINIC}))"
    )
    if table in TABLES[-2:]:
        visible = (
            f"({ADMIN}) OR (({CONSUMER}) AND {table}.clinic_id={CLINIC} AND {table}.job_id={JOB})"
        )
    recipient_visible = (
        f"({RECIPIENT}) AND ({table}.clinic_id IS NULL OR {table}.clinic_id={CLINIC})"
    )
    if table == TABLES[-2]:
        recipient_visible = (
            f"({RECIPIENT}) AND {table}.clinic_id={CLINIC} AND {table}.job_id={JOB} "
            f"AND {table}.operation_key=concat('media',chr(58),{READ_ASSET},chr(58),'preview')"
        )
    elif table == TABLES[-1]:
        recipient_visible = (
            f"({RECIPIENT}) AND {table}.clinic_id={CLINIC} AND {table}.job_id={JOB} "
            f"AND EXISTS(SELECT 1 FROM source_permission_usage u WHERE u.id={table}.usage_id "
            f"AND u.operation_key=concat('media',chr(58),{READ_ASSET},chr(58),'preview'))"
        )
    visible = f"({visible}) OR ({recipient_visible})"
    if table in TABLES[:3]:
        catalogue_visible = (
            f"({CATALOGUE}) AND ({table}.clinic_id IS NULL OR {table}.clinic_id={CLINIC})"
        )
        if table == TABLES[1]:
            catalogue_visible += (
                " AND EXISTS (SELECT 1 FROM source_permission_revisions cr "
                f"WHERE cr.grant_id={table}.id AND cr.revision={table}.current_revision "
                f"AND ({_catalogue_snapshot('cr')}))"
            )
        elif table == TABLES[2]:
            catalogue_visible += f" AND ({_catalogue_snapshot(table)})"
        visible = f"({visible}) OR ({catalogue_visible})"
    insert = ADMIN
    if table == TABLES[0]:
        insert = f"({ADMIN}) AND created_by={ACTOR}"
    elif table == TABLES[2]:
        insert = f"({ADMIN}) AND recorded_by={ACTOR}"
    elif table == TABLES[3]:
        insert = f"({ADMIN}) AND actor_id={ACTOR}"
    elif table == TABLES[4]:
        insert = f"""({CONSUMER}) AND clinic_id={CLINIC} AND job_id={JOB}
            AND ((actor_id={ACTOR} AND worker_id IS NULL AND worker_attempt IS NULL)
              OR (actor_id IS NULL AND worker_id={WORKER} AND worker_attempt={ATTEMPT}))
            AND EXISTS (SELECT 1 FROM plan_generation_jobs j WHERE j.id=job_id
                AND j.clinic_id=source_permission_usage.clinic_id
                AND j.patient_id IS NOT DISTINCT FROM source_permission_usage.patient_id
                AND j.edit_count=source_permission_usage.plan_revision)"""
    elif table == TABLES[5]:
        insert = f"""({CONSUMER}) AND clinic_id={CLINIC} AND job_id={JOB}
            AND EXISTS (SELECT 1 FROM source_permission_usage u WHERE u.id=usage_id
                AND u.job_id=source_permission_dependencies.job_id
                AND u.scope_key=source_permission_dependencies.scope_key)
            AND EXISTS (SELECT 1 FROM source_permission_grants g WHERE g.id=grant_id
                AND (g.clinic_id IS NULL OR g.clinic_id={CLINIC}))"""
    statements = [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
    ]
    for suffix in ("read", "insert", "update"):
        statements.append(f"DROP POLICY IF EXISTS permission_{suffix} ON {table}")
    statements += [
        f"CREATE POLICY permission_read ON {table} FOR SELECT USING ({visible})",
        f"CREATE POLICY permission_insert ON {table} FOR INSERT WITH CHECK ({insert})",
    ]
    if table == TABLES[1]:
        statements.append(
            f"CREATE POLICY permission_update ON {table} FOR UPDATE USING ({ADMIN}) WITH CHECK ({ADMIN})"
        )
    return statements


GUARD_SQL = """
CREATE OR REPLACE FUNCTION guard_source_permission_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Source permission history is immutable' USING ERRCODE='23514';
END $$;
CREATE OR REPLACE FUNCTION guard_source_permission_head() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW)-'current_revision') IS DISTINCT FROM (to_jsonb(OLD)-'current_revision')
       OR NEW.current_revision <> OLD.current_revision + 1 THEN
        RAISE EXCEPTION 'Permission scope is immutable and revision must advance once' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
"""


def apply_source_permission_policies(bind):
    if bind.dialect.name != "postgresql":
        return []
    applied = []

    def run(conn):
        existing = [
            t
            for t in TABLES
            if conn.execute(text("SELECT to_regclass(:table)"), {"table": t}).scalar()
        ]
        if not existing:
            return
        conn.execute(text(GUARD_SQL))
        for table in existing:
            for sql in policy_sql(table):
                conn.execute(text(sql))
            conn.execute(text(f"DROP TRIGGER IF EXISTS permission_history_immutable ON {table}"))
            if table in IMMUTABLE:
                conn.execute(
                    text(
                        f"CREATE TRIGGER permission_history_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION guard_source_permission_history()"
                    )
                )
            else:
                conn.execute(
                    text(
                        f"CREATE TRIGGER permission_history_immutable BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION guard_source_permission_head()"
                    )
                )
            applied.append(table)

    if isinstance(bind, Engine):
        with bind.begin() as conn:
            run(conn)
    else:
        run(bind)
    return applied


def drop_source_permission_policies(bind):
    if bind.dialect.name != "postgresql":
        return []
    dropped = []

    def run(conn):
        for table in reversed(TABLES):
            if not conn.execute(text("SELECT to_regclass(:table)"), {"table": table}).scalar():
                continue
            for suffix in ("read", "insert", "update"):
                conn.execute(text(f"DROP POLICY IF EXISTS permission_{suffix} ON {table}"))
            dropped.append(table)

    if isinstance(bind, Engine):
        with bind.begin() as conn:
            run(conn)
    else:
        run(bind)
    return dropped


def restrict_source_permission_privileges(connection):
    """Undo broad default/runtime bootstrap grants without removing normal reads.

    Migration role retains DDL/cleanup rights; runtime never needs DELETE or
    TRUNCATE. Only the mutable grant-head table needs UPDATE.
    """
    if connection.dialect.name != "postgresql":
        return
    for table in TABLES:
        if not connection.execute(text("SELECT to_regclass(:table)"), {"table": table}).scalar():
            continue
        rights = "DELETE, TRUNCATE" if table == TABLES[1] else "UPDATE, DELETE, TRUNCATE"
        rows = connection.execute(
            # role_table_grants omits PUBLIC. Read the actual ACL, including
            # ordinary group roles whose grants could be inherited by runtime.
            # Table ownership/superuser delegation remains an operator boundary.
            text("""SELECT DISTINCT CASE WHEN acl.grantee=0 THEN 'PUBLIC' ELSE grantee.rolname END
                FROM pg_class c
                CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) acl
                LEFT JOIN pg_roles grantee ON grantee.oid=acl.grantee
                WHERE c.oid=to_regclass(:table) AND acl.grantee<>c.relowner
                AND (grantee.rolname IS NULL OR grantee.rolname<>current_user)"""),
            {"table": table},
        )
        for (grantee,) in rows:
            role = (
                "PUBLIC"
                if grantee == "PUBLIC"
                else connection.dialect.identifier_preparer.quote(grantee)
            )
            # Remove onward delegation of forbidden writes, preserving reads.
            connection.execute(text(f"REVOKE {rights} ON {table} FROM {role} CASCADE"))
