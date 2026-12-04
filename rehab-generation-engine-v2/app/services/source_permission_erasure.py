"""Erase patient-linked permission receipts through the maintenance owner.

Ordinary runtime grants and immutable-history guards remain unchanged. This
server-only lifecycle operation validates the patient enrollment and uses one
transaction for the erasure fence, bounded deletes and restoration of guards.
No networking or provider calls occur in this transaction.
"""

from sqlalchemy import text

TABLES = tuple("source_permission_" + suffix for suffix in (
    "resources", "grants", "revisions", "events", "usage", "dependencies",
))
IMMUTABLE = tuple(table for table in TABLES if table != "source_permission_grants")


class PermissionErasureError(RuntimeError):
    pass


def erase_source_permissions(patient_id: int, user_id: int, clinic_id: int) -> dict[str, int]:
    from app.db.database import engine

    with engine.begin() as connection:
        return erase_on_connection(connection, patient_id, user_id, clinic_id)


def erase_on_connection(connection, patient_id: int, user_id: int, clinic_id: int) -> dict[str, int]:
    """Caller owns commit/rollback. IDs come from the authenticated patient route."""
    # A caller catching an authority/SQL failure cannot commit disabled guards
    # or a partial erasure. Roll back our whole operation to a savepoint.
    with connection.begin_nested():
        return _erase_transaction(connection, patient_id, user_id, clinic_id)


def _erase_transaction(connection, patient_id: int, user_id: int, clinic_id: int) -> dict[str, int]:
    if any(type(value) is not int or value <= 0 for value in (patient_id, user_id, clinic_id)):
        raise PermissionErasureError("Verified patient enrollment required")
    if connection.dialect.name != "postgresql":
        raise PermissionErasureError("Permission erasure requires PostgreSQL")
    present = [connection.execute(text("SELECT to_regclass(:table)"), {"table": table}).scalar() for table in TABLES]
    if not any(present):
        return {}  # Older host with no permission receipts: nothing to erase.
    if not all(present):
        raise PermissionErasureError("Incomplete permission schema")

    from app.features.plan_generation.infrastructure.permission_patient_scope import lock_permission_patient
    lock_permission_patient(connection, patient_id)
    # No permission table SELECT precedes this barrier. A runtime write cannot
    # retain ACCESS SHARE while waiting on an erasure's patient barrier.
    for table in ("patients", "plan_generation_jobs", *TABLES):
        trusted = connection.execute(text("""SELECT c.relowner=r.oid
            FROM pg_class c CROSS JOIN pg_roles r
            WHERE c.oid=to_regclass(:table) AND r.rolname=current_user"""), {"table": table}).scalar()
        if not trusted:
            raise PermissionErasureError("Protected permission maintenance owner required")
    # Existing clinical policies require the explicit trusted system marker,
    # even for the ordinary migration owner. Permission policies ignore it.
    # In particular, job-only grant scopes must not miss RLS-hidden jobs.
    bypass_before = connection.execute(text("SELECT current_setting('app.bypass_rls',true)")).scalar()
    connection.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
    # Clinical FORCE RLS stays enabled. Its trusted system predicate permits
    # this verified owner to validate enrollment and update the marker. Table
    # DDL here would deadlock a clinical reader holding ACCESS SHARE while it
    # waits for our patient barrier. Do not lock or alter the clinical table.
    patient = connection.execute(text("""SELECT id FROM patients
        WHERE id=:pid AND user_id=:uid AND clinic_id=:clinic"""),
        {"pid": patient_id, "uid": user_id, "clinic": clinic_id}).scalar()
    if patient is None:
        raise PermissionErasureError("Verified patient enrollment required")
    for table in TABLES:
        protected = connection.execute(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:table)"), {"table": table}).scalar_one()
        if not protected:
            raise PermissionErasureError("Permission history protections required")
    connection.execute(text("LOCK TABLE " + ", ".join(TABLES) + " IN ACCESS EXCLUSIVE MODE"))
    connection.execute(text("""UPDATE patients SET
        source_permission_erased_at=COALESCE(source_permission_erased_at,clock_timestamp())
        WHERE id=:pid AND user_id=:uid AND clinic_id=:clinic"""),
        {"pid": patient_id, "uid": user_id, "clinic": clinic_id})
    for table in TABLES:
        connection.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
    for table in IMMUTABLE:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER permission_history_immutable"))

    params = {"pid": patient_id, "clinic": clinic_id}
    # Grant identity is immutable across revisions. Include job-only contexts,
    # which name a patient indirectly; do not retain them as supposedly public.
    target = """SELECT DISTINCT grant_id FROM source_permission_revisions
        WHERE snapshot #>> '{scope,context,patient_id}' = CAST(:pid AS text)
           OR snapshot #>> '{scope,context,job_id}' IN
               (SELECT id FROM plan_generation_jobs WHERE patient_id=:pid)"""
    grants = list(connection.execute(text(target), params).scalars())
    if grants:
        params["grants"] = grants
        inconsistent = connection.execute(text("""SELECT EXISTS(
            SELECT 1 FROM source_permission_revisions WHERE grant_id=ANY(:grants)
            AND (clinic_id IS DISTINCT FROM :clinic
                OR snapshot #>> '{scope,context,clinic_id}' IS DISTINCT FROM CAST(:clinic AS text)
                OR NOT (COALESCE(snapshot #>> '{scope,context,patient_id}' = CAST(:pid AS text),false)
                OR COALESCE(snapshot #>> '{scope,context,job_id}' IN
                    (SELECT id FROM plan_generation_jobs WHERE patient_id=:pid),false))
                OR (snapshot #>> '{scope,context,patient_id}' IS NOT NULL
                    AND snapshot #>> '{scope,context,patient_id}' <> CAST(:pid AS text))
                OR (snapshot #>> '{scope,context,job_id}' IS NOT NULL
                    AND snapshot #>> '{scope,context,job_id}' NOT IN
                        (SELECT id FROM plan_generation_jobs WHERE patient_id=:pid))))"""), params).scalar()
        if inconsistent:
            raise PermissionErasureError("Patient authority scope changed across history")
        foreign_head = connection.execute(text("""SELECT EXISTS(
            SELECT 1 FROM source_permission_grants WHERE id=ANY(:grants)
            AND clinic_id IS DISTINCT FROM :clinic)"""), params).scalar()
        if foreign_head:
            raise PermissionErasureError("Patient authority tenant is inconsistent")
        foreign = connection.execute(text("""SELECT EXISTS(
            SELECT 1 FROM source_permission_dependencies d
            JOIN source_permission_usage u ON u.id=d.usage_id
            WHERE d.grant_id=ANY(:grants) AND u.patient_id<>:pid)"""), params).scalar()
        if foreign:
            raise PermissionErasureError("Patient-scoped authority has foreign dependencies")
    counts = {}
    counts["source_permission_dependencies"] = connection.execute(text("""
        DELETE FROM source_permission_dependencies WHERE usage_id IN
        (SELECT id FROM source_permission_usage WHERE patient_id=:pid)"""), params).rowcount
    counts["source_permission_usage"] = connection.execute(text(
        "DELETE FROM source_permission_usage WHERE patient_id=:pid"), params).rowcount
    if grants:
        counts["source_permission_events"] = connection.execute(text(
            "DELETE FROM source_permission_events WHERE grant_id=ANY(:grants)"), params).rowcount
        counts["source_permission_revisions"] = connection.execute(text(
            "DELETE FROM source_permission_revisions WHERE grant_id=ANY(:grants)"), params).rowcount
        counts["source_permission_grants"] = connection.execute(text(
            "DELETE FROM source_permission_grants WHERE id=ANY(:grants)"), params).rowcount
    # The deferred grant-head/revision FK has queued constraint trigger events.
    # Check it now, after both sides were removed, before ALTER TABLE restores
    # history guards. PostgreSQL refuses that DDL while events remain pending.
    connection.execute(text("SET CONSTRAINTS fk_permission_current_revision IMMEDIATE"))
    for table in IMMUTABLE:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER permission_history_immutable"))
    for table in TABLES:
        connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    connection.execute(text("SET CONSTRAINTS fk_permission_current_revision DEFERRED"))
    connection.execute(text("SELECT set_config('app.bypass_rls',:before,true)"), {"before": bypass_before or ""})
    return counts
