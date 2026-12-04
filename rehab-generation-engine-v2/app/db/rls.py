"""Row-Level Security (RLS) tenant-isolation policies — defense-in-depth.

The application already enforces clinic scoping in code (get_current_clinic_id +
TenancyViolation + the denormalized clinic_id columns). RLS is a database-level
BACKSTOP: even a query that forgets its clinic_id filter cannot leak across
clinics once isolation is active.

SAFE-BY-DEFAULT DESIGN
The policies are PERMISSIVE and "allow-when-unset":

    current_setting('app.clinic_id', true) IS NULL
      OR clinic_id = current_setting('app.clinic_id', true)::int

`current_setting(_, true)` returns NULL (it does not error) when the session
variable is unset. So:
  * variable UNSET  -> the first clause is true -> ALL rows visible -> behavior
    is byte-identical to a table with no RLS (NON-BREAKING).
  * variable SET    -> only rows for that clinic are visible (ENFORCEMENT).

This lets RLS be enabled on tables with zero behavioral change, and protection
switches on only where the app explicitly sets app.clinic_id per transaction
(wired in a later stage, behind a feature flag). NULL clinic_id rows remain
visible (legacy/system rows that predate tenanting) — isolation tightens without
orphaning existing data.

PARITY
RLS is Postgres-only and is NOT part of SQLAlchemy metadata, so
Base.metadata.create_all does not create it. apply_rls_policies() is therefore
called BOTH from the alembic migration (production) AND from the create_all
paths (create_missing_tables + the test harness) so prod and tests match.
On non-Postgres engines (e.g. SQLite in the fast test job) it is a no-op.
"""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger(__name__)

# The session variable the policies read. SET (LOCAL) by the request lifecycle
# in a later stage; unset here, so policies allow-all until then.
RLS_SETTING = "app.clinic_id"

# Authenticated recipient identity for user-owned tables. This is deliberately
# separate from clinic context: clinic isolation alone still permits a missing
# application filter to expose another user in the same clinic.
RLS_USER_SETTING = "app.user_id"

# GUC a trusted system session sets to opt out of tenant scoping entirely.
#
# Only meaningful under the strict policy. Under the permissive policy an unset
# app.clinic_id already means "see everything", so nothing needs to ask.
RLS_BYPASS_SETTING = "app.bypass_rls"

# Flag gating the strict (fail-closed) policy. Default OFF: with it off the
# generated SQL is byte-identical to what production runs today.
RLS_STRICT_FLAG = "rls_strict"


def strict_rls_enabled() -> bool:
    """Whether the migrations install fail-closed policies.

    Read from the environment (`FEATURE_FLAG_RLS_STRICT`) only (E2-1). The
    `rls_strict` feature-flag ROW never decided anything: migrations build this
    DDL in a fresh process whose flag cache is empty, the API and worker
    processes never load that cache at boot, and a rollout below 100 % made the
    answer random per call. The policy is a property of the database, set when
    the migrations run, and the runtime does not consult this function at all
    (rls_session marks every session for whichever policy is installed).
    """
    try:
        from app.services.feature_flags import _read_env_override

        return bool(_read_env_override(RLS_STRICT_FLAG))
    except Exception:
        # If the environment cannot be read, keep today's behaviour rather than
        # silently switching a tenant-isolation policy.
        return False


# Stage 1 surface: the first two clinic-scoped clinical tables that carry a
# clinic_id column. (ai_audit_logs is intentionally excluded — it has
# patient_id, not clinic_id.)
_RLS_TABLES_STAGE1: tuple[str, ...] = (
    "rehab_plans",
    "daily_tasks",
)

# Stage 2 surface: the crown-jewel patient clinical / plan / safety / consent
# tables that (a) carry a clinic_id column and (b) belong to exactly one clinic
# in normal operation. Adding these is behaviourally inert until app.clinic_id
# is set per transaction (allow-when-unset policy + feature flag off), so this
# only widens the DB-level backstop; it changes nothing today.
#
# Deliberately EXCLUDED (each deferred to a later, separately-validated stage):
#   * auth / clinic-resolution tables read BEFORE the session var is set —
#     doctor_clinic_memberships, clinic_domains, invite_tokens — isolating these
#     could break login / onboarding / clinic-switching once enforced;
#   * cross-clinic relationship / collaboration tables — doctor_patient,
#     doctor_patient_assignment_events, mdt_teams, mdt_case_conferences,
#     support_conversations;
#   * doctor (non-patient) reputation / reward / action logs — doctor_actions,
#     doctor_reviews, doctor_reward_ledger;
#   * worker-written concurrency tables whose background sessions may carry no
#     clinic context — active_plan_mutex (plan_generation_jobs joined in v1132);
#   * patient_enrollment_events (consulted during login) and
#     pilot_study_participants / quarantined_uploads (cross-clinic admin views).
# Tables that are tenant-scoped only via patient_id (no clinic_id column) —
# patient_allergies, patient_lab_results, patient_consent_records, nurse_visits,
# caregiver_links — cannot use this clinic_id policy and need a subquery/denorm
# policy in a later stage.
_RLS_TABLES_STAGE2: tuple[str, ...] = (
    "patients",
    "patient_referrals",
    "patient_medications",
    "medication_intake_logs",
    "rehab_phases",
    "plan_exercises",
    "rehab_progress",
    "universal_assessments",
    "adverse_events",
    "adverse_event_feedback",
    "teleconsult_sessions",
    "task_schedules",
    "plan_delivery_confirmation",
    "plan_visibility_rules",
    "patient_points",
    # Teach-back checks carry the patient's comprehension of safety-critical
    # instructions, with a non-nullable clinic_id, so direct clinic isolation is
    # the right shape. Without a policy these would be cross-clinic readable —
    # which the coverage test caught before this shipped.
    "patient_teach_back",
    # Added v1074/v1075. Both carry a non-nullable clinic_id and neither is
    # cross-clinic by design, so plain clinic isolation is the right shape --
    # and CI's coverage gate caught both before they shipped.
    #
    #   plan_generation_episodes  a patient's generation attempt budget, opened
    #                             by one clinic. Readable across clinics it
    #                             would expose who is being planned for where.
    #   patient_devices           clinic inventory carrying an encrypted serial
    #                             and the patient it is issued to.
    #
    # Note care_transition_packets is deliberately NOT here: a handover crosses
    # organisations, so it has no single clinic_id to filter on and names its
    # sender and receiver instead. The gate agrees -- it did not flag it.
    "plan_generation_episodes",
    "patient_devices",
    # Added v1088. Executable, plan-version-scoped monitoring prescriptions:
    # thresholds and trend windows a clinician confirmed for ONE patient at ONE
    # clinic. Both patient_id and clinic_id are non-nullable (see
    # app/models/plan_monitoring_rule.py), and nothing about a monitoring rule
    # crosses organisations, so plain clinic isolation is the correct and most
    # restrictive shape available.
    #
    # Without a policy these rows were cross-clinic readable: /health reported
    # them under tenant_tables_unaccounted, which is how they were found. The
    # section was retired on 2026-10-01 and nothing writes the table now; it
    # stays (no migration), and so does its policy.
    "plan_monitoring_rules",
    # Clinical source documents contain encrypted full case-history text and
    # belong to exactly one patient at one clinic. Direct clinic isolation is
    # the most restrictive correct policy; patient ownership is additionally
    # enforced by the upload/generation API.
    "clinical_documents",
    # Durable generation intent, approved delivery receipts and preview media
    # belong to one clinic. Cover both reads and writes at the database layer;
    # an application predicate must not be their only tenant boundary.
    "plan_activation_receipts",
    "plan_generation_media",
    "plan_generation_request_receipts",
    "plan_media_imports",
    # Added v1222 (V3). A doctor's Add Video attempts for one plan at one clinic.
    "plan_media_url_submissions",
    # Added v1132. The generation queue and its spend telemetry carry clinic_id.
    # Background sessions keep working: an unset clinic allows all under the
    # permissive policy and gets the bypass under the strict one.
    "plan_generation_jobs",
    "llm_usage_logs",
)

# The full surface apply_rls_policies operates on. Both stages combined.
RLS_TABLES: tuple[str, ...] = _RLS_TABLES_STAGE1 + _RLS_TABLES_STAGE2

_POLICY_SUFFIX = "clinic_isolation"


def _policy_sql(table: str, *, strict: bool | None = None) -> list[str]:
    policy = f"{table}_{_POLICY_SUFFIX}"
    # NULLIF(..., '') maps an empty-string setting to NULL so the allow-when-unset
    # clause also covers the "reset" state (SET LOCAL leaves an empty string when
    # cleared). Without this, an empty app.clinic_id would make the ::int cast
    # raise "invalid input syntax for type integer". The cast only runs when the
    # value is a non-empty string, so it is always a valid integer.
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    if strict is None:
        strict = strict_rls_enabled()
    if strict:
        # Deny unless matched. "Context not set" is a bug, and a bug must not
        # widen visibility to every clinic; a trusted system session says so
        # explicitly instead.
        cond = (
            f"current_setting('{RLS_BYPASS_SETTING}', true) = 'on' "
            f"OR ({setting} IS NOT NULL "
            f"AND {table}.clinic_id = {setting}::int)"
        )
    else:
        cond = f"{setting} IS NULL OR {table}.clinic_id = {setting}::int"
    return [
        # Enabling RLS is idempotent (no-op if already enabled).
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        # FORCE so the policy also applies to the table OWNER. Without this, a
        # connection as the owning role bypasses RLS (and superusers always
        # bypass it regardless). The app should connect as a NON-superuser; FORCE
        # closes the owner-bypass case as defense-in-depth. Idempotent.
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        # Drop-then-create makes policy creation idempotent (no reliable
        # CREATE POLICY IF NOT EXISTS across supported PG versions).
        f"DROP POLICY IF EXISTS {policy} ON {table}",
        f"CREATE POLICY {policy} ON {table} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


def apply_rls_policies(bind: Engine | Connection) -> list[str]:
    """Idempotently enable RLS + (re)create the permissive clinic-isolation
    policy on each Stage-1 table. Postgres-only; no-op elsewhere.

    Returns the list of tables policies were applied to (empty on non-Postgres).
    """
    dialect = bind.dialect.name
    if dialect != "postgresql":
        logger.debug("[RLS] dialect=%s -> skipping (RLS is Postgres-only)", dialect)
        return []

    from app.db.native_media_rls import apply_media_registration_policies, apply_native_media_policies
    from app.db.source_permission_rls import apply_source_permission_policies

    apply_source_permission_policies(bind)
    # The native managed-object policies (v1204) on the models path too: a
    # schema built from the models must not leave managed_media_objects
    # without the default-deny RLS the migration forces (RC-028).
    apply_native_media_policies(bind)
    # Per-clinic registrations of registry videos (v1208), same principal contexts.
    apply_media_registration_policies(bind)
    # Preserve the Stage-1 return contract used by callers and coverage checks.
    applied: list[str] = []

    def _run(conn: Connection) -> None:
        for table in RLS_TABLES:
            # Only touch tables that actually exist (create_all order / partial
            # schemas): skip silently if absent.
            exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
            if exists is None:
                logger.debug("[RLS] table %s absent -> skip", table)
                continue
            for stmt in _policy_sql(table):
                conn.execute(text(stmt))
            applied.append(table)

    # Accept either an Engine or an already-open Connection (the migration
    # passes a Connection; the create_all paths pass an Engine).
    if isinstance(bind, Engine):
        with bind.begin() as conn:
            _run(conn)
    else:
        _run(bind)

    if applied:
        logger.info("[RLS] enabled tenant-isolation policy on: %s", ", ".join(applied))
    return applied


# ============================================================================
# Stage 3: patient-scoped tables (no clinic_id column of their own)
# ============================================================================
# These clinical tables are tenant-scoped INDIRECTLY, through their patient: a
# row belongs to whatever clinic its patient belongs to. Each has a NOT-NULL
# patient_id but no clinic_id, so the Stage-1/2 policy (which compares a
# clinic_id column) cannot apply. The policy instead resolves the clinic by
# joining through the patients table:
#
#     patient_id IN (SELECT id FROM patients WHERE clinic_id = <app.clinic_id>)
#
# Same allow-when-unset guarantee: when app.clinic_id is unset the leading
# NULLIF(...) IS NULL clause is true and the subquery is never evaluated, so all
# rows are visible (byte-identical to no RLS). When set, only rows whose patient
# belongs to that clinic are visible. The patients lookup is itself under the
# Stage-2 policy, but since the subquery also filters WHERE clinic_id = <id> the
# result is the same set either way (no recursion: these tables do not appear in
# the patients policy).
_PATIENT_SCOPED_POLICY_SUFFIX = "clinic_isolation_via_patient"

# The table the subquery resolves the clinic through.
_PARENT_TABLE = "patients"

RLS_PATIENT_SCOPED_TABLES: tuple[str, ...] = (
    "patient_education_reviews",
    "patient_allergies",
    "patient_lab_results",
    "patient_consent_records",
    "nurse_visits",
    "caregiver_links",
    # PATIENT-scoped rather than direct clinic_id, despite the table carrying a
    # denormalised clinic_id. That column is nullable (it mirrors the v947
    # convention and is populated best-effort at insert), so a direct
    # clinic_id = current_setting(...) policy would behave differently for rows
    # where it is NULL. Deriving the clinic from the patients row keeps one
    # authoritative answer, and matches nurse_visits, which has the same shape:
    # a per-patient clinical record with a convenience clinic column.
    "rehab_sessions",
    # Legacy rows with unknowable plan lineage remain PHI and require the same
    # patient-derived clinic boundary as operational session rows.
    "rehab_session_lineage_archive",
    # Master Patient Index rows that hang off ONE patient. They hold identity
    # material (hashed identifiers, prior names), so they take the same
    # patient-derived clinic boundary as any other per-patient record.
    #
    # patient_match_candidates and patient_merge_log are deliberately NOT here:
    # each references TWO patients, and the whole point of a duplicate candidate
    # is that those two records may sit in different clinics. A clinic-scoped
    # policy would hide exactly the cross-clinic duplicate the index exists to
    # surface. Access to those is governed at the endpoint by role instead.
    "patient_identifiers",
    "patient_aliases",
    # Added v1088. An MDT-to-rehab-plan handoff proposal. It hangs off ONE
    # patient (patient_id NOT NULL) and carries NO clinic_id at all -- verified
    # against app/models/mdt_coordination.py, where the constructor in
    # api/endpoints/mdt_coordination.py sets no clinic either. So a direct
    # clinic_id policy is not available to it, and the clinic must be derived
    # from the patients row, exactly as nurse_visits does.
    #
    # This is deliberately the patient-scoped family and not the recipient
    # family: a proposal names a proposer and an approver, but its SUBJECT is
    # the patient, and the patient is what fixes the clinic boundary.
    #
    # Without a policy these rows -- which carry clinical_reason free text about
    # a named patient -- were cross-clinic readable. /health reported the table
    # under tenant_tables_unaccounted, which is how it was found.
    "mdt_plan_change_proposals",
    # Added v1132. The tamper-evident audit row of each generated plan hangs
    # off one patient and carries no clinic column.
    "evidence_ledger",
)

# Added v1132. The generation's call and event ledgers carry only job_id; their
# clinic is the job's, resolved through plan_generation_jobs exactly as the
# patient-scoped family resolves through patients.
RLS_JOB_SCOPED_TABLES: tuple[str, ...] = ("plan_generation_calls", "plan_generation_events", "plan_presentation_refreshes")
_JOB_SCOPED_POLICY_SUFFIX = "clinic_isolation_via_job"


def _patient_scoped_policy_sql(
    table: str,
    *,
    fk_column: str = "patient_id",
    parent_table: str = _PARENT_TABLE,
    parent_pk: str = "id",
    suffix: str = _PATIENT_SCOPED_POLICY_SUFFIX,
    strict: bool | None = None,
) -> list[str]:
    """DDL for the patient-scoped (subquery) clinic-isolation policy on one table.

    Parameterised (fk_column / parent_table / parent_pk) so the exact SQL can be
    exercised against throwaway tables in tests without touching real tables.
    """
    policy = f"{table}_{suffix}"
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    scoped = (
        f"{table}.{fk_column} IN "
        f"(SELECT {parent_pk} FROM {parent_table} "
        f"WHERE {parent_table}.clinic_id = {setting}::int)"
    )
    if strict is None:
        strict = strict_rls_enabled()
    if strict:
        cond = (
            f"current_setting('{RLS_BYPASS_SETTING}', true) = 'on' "
            f"OR ({setting} IS NOT NULL AND {scoped})"
        )
    else:
        cond = f"{setting} IS NULL OR {scoped}"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {policy} ON {table}",
        f"CREATE POLICY {policy} ON {table} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


def apply_patient_scoped_rls_policies(bind: Engine | Connection) -> list[str]:
    """Idempotently enable RLS + the permissive patient-scoped clinic-isolation
    policy on each Stage-3 table. Postgres-only; no-op elsewhere.

    The policy resolves the clinic through the patients table, so patients must
    exist; if patients (or a target table) is absent it is skipped silently.

    Returns the list of tables policies were applied to (empty on non-Postgres).
    """
    dialect = bind.dialect.name
    if dialect != "postgresql":
        logger.debug("[RLS] dialect=%s -> skipping patient-scoped (Postgres-only)", dialect)
        return []

    applied: list[str] = []

    def _run(conn: Connection) -> None:
        parent = conn.execute(text("SELECT to_regclass(:t)"), {"t": _PARENT_TABLE}).scalar()
        if parent is None:
            logger.debug("[RLS] parent %s absent -> skip patient-scoped", _PARENT_TABLE)
            return
        for table in RLS_PATIENT_SCOPED_TABLES:
            exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
            if exists is None:
                logger.debug("[RLS] table %s absent -> skip", table)
                continue
            for stmt in _patient_scoped_policy_sql(table):
                conn.execute(text(stmt))
            applied.append(table)
        for table in RLS_PATIENT_CARE_SCOPED_TABLES:
            if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
                continue
            for stmt in _patient_care_policy_sql(table):
                conn.execute(text(stmt))
            applied.append(table)
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": "plan_generation_jobs"}).scalar():
            for table in RLS_JOB_SCOPED_TABLES:
                if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
                    continue
                for stmt in _patient_scoped_policy_sql(
                    table,
                    fk_column="job_id",
                    parent_table="plan_generation_jobs",
                    suffix=_JOB_SCOPED_POLICY_SUFFIX,
                ):
                    conn.execute(text(stmt))
                applied.append(table)

    if isinstance(bind, Engine):
        with bind.begin() as conn:
            _run(conn)
    else:
        _run(bind)

    if applied:
        logger.info("[RLS] enabled patient-scoped isolation on: %s", ", ".join(applied))
    return applied


# ============================================================================
# Patient-care scope: rows readable by the patient and their assigned doctor
# ============================================================================
# A check-in review (daily_log_reviews, RC-029) holds a patient's reported pain
# and review codes. Clinic isolation alone would let every member of the clinic
# -- another patient's session, an unassigned doctor -- read it. Within the
# clinic, a row is visible only to the patient themself (patients.user_id) and to
# a doctor with an ACTIVE assignment (the conditions of
# doctor_patient.active_assignment_filter: same clinic, status active, episode
# not ended). Writes take the same condition, so the patient's own check-in
# request writes its reviews and nobody else's session can.
# patient_clinical_entries (v1228, Patient 360 2026-10-18): a clinician's statements about a patient's
# chart -- histories, precautions, free clinical text -- carry the same audience.
RLS_PATIENT_CARE_SCOPED_TABLES: tuple[str, ...] = ("daily_log_reviews", "patient_clinical_entries")
_PATIENT_CARE_POLICY_SUFFIX = "patient_care_scope"


def _patient_care_condition(table: str) -> str:
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    user = f"NULLIF(current_setting('{RLS_USER_SETTING}', true), '')"
    return (
        f"{table}.patient_id IN (SELECT id FROM patients WHERE patients.clinic_id = {setting}::int) "
        f"AND {user} IS NOT NULL AND ("
        f"EXISTS (SELECT 1 FROM patients p_self WHERE p_self.id = {table}.patient_id "
        f"AND p_self.user_id = {user}::int) "
        f"OR EXISTS (SELECT 1 FROM doctor_patient dp_care WHERE dp_care.patient_id = {table}.patient_id "
        f"AND dp_care.doctor_id = {user}::int AND dp_care.clinic_id = {setting}::int "
        "AND dp_care.status = 'active' AND dp_care.episode_ended_at IS NULL))"
    )


def _patient_care_policy_sql(table: str, *, strict: bool | None = None) -> list[str]:
    """DDL for the patient-care policy (patient + actively assigned doctor)."""
    policy = f"{table}_{_PATIENT_CARE_POLICY_SUFFIX}"
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    scoped = _patient_care_condition(table)
    if strict is None:
        strict = strict_rls_enabled()
    if strict:
        cond = (
            f"current_setting('{RLS_BYPASS_SETTING}', true) = 'on' "
            f"OR ({setting} IS NOT NULL AND {scoped})"
        )
    else:
        # The convention of every family here: a session with no clinic is a
        # trusted system session (rls_session marks web sessions explicitly).
        cond = f"{setting} IS NULL OR ({scoped})"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {policy} ON {table}",
        f"CREATE POLICY {policy} ON {table} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


# ============================================================================
# Stage 4: recipient-scoped notification surfaces
# ============================================================================
# Notifications are not ordinary patient children. A row has a recipient and
# may additionally refer to a patient; caregiver_alerts names its recipient via
# caregiver_link_id. A patient-only predicate would therefore be incomplete:
# it could expose a clinic's notification to a user who no longer belongs to
# that clinic. These policies require BOTH sides of the relationship to agree.
RLS_RECIPIENT_SCOPED_TABLES: tuple[str, ...] = (
    "notifications",
    "caregiver_alerts",
)

_RECIPIENT_SCOPED_POLICY_SUFFIX = "clinic_isolation_via_recipient"


def _recipient_membership_sql(*, user_expression: str, setting: str) -> str:
    """SQL proving that a notification recipient currently belongs to clinic.

    Users intentionally have no clinic_id. Their authoritative affiliation is
    one of: active patient enrollment, active doctor/clinic-admin membership,
    an active caregiver link to an active patient, or an assigned nurse visit.
    Platform-wide callers use the explicit app.bypass_rls path.
    """
    return (
        "("
        f"EXISTS (SELECT 1 FROM patients p_recipient WHERE p_recipient.user_id = {user_expression} "
        f"AND p_recipient.clinic_id = {setting}::int AND p_recipient.enrollment_status = 'active') "
        "OR EXISTS (SELECT 1 FROM doctor_clinic_memberships dcm "
        f"WHERE dcm.doctor_user_id = {user_expression} AND dcm.clinic_id = {setting}::int "
        "AND dcm.status = 'active' AND dcm.left_at IS NULL) "
        "OR EXISTS (SELECT 1 FROM caregiver_links cl_recipient "
        "JOIN patients p_caregiver ON p_caregiver.id = cl_recipient.patient_id "
        f"WHERE cl_recipient.caregiver_user_id = {user_expression} "
        "AND cl_recipient.is_active IS TRUE "
        f"AND p_caregiver.clinic_id = {setting}::int "
        "AND p_caregiver.enrollment_status = 'active') "
        "OR EXISTS (SELECT 1 FROM nurse_visits nv_recipient "
        "JOIN patients p_nurse ON p_nurse.id = nv_recipient.patient_id "
        f"WHERE nv_recipient.assigned_nurse_user_id = {user_expression} "
        f"AND p_nurse.clinic_id = {setting}::int)"
        ")"
    )


def _recipient_scoped_condition(table: str) -> str:
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    user_setting = f"NULLIF(current_setting('{RLS_USER_SETTING}', true), '')"
    if table == "notifications":
        recipient = _recipient_membership_sql(
            user_expression="notifications.user_id", setting=setting
        )
        patient = (
            "(notifications.patient_id IS NULL OR EXISTS "
            "(SELECT 1 FROM patients p_subject "
            "WHERE p_subject.id = notifications.patient_id "
            f"AND p_subject.clinic_id = {setting}::int))"
        )
        return f"(notifications.user_id = {user_setting}::int AND {recipient} AND {patient})"
    if table == "caregiver_alerts":
        # An access notice has to outlive the link it is about. A revocation is
        # written against the very link it deactivates, so a policy that
        # demanded `is_active` made that notice unwritable AND unreadable --
        # silently breaking "Kamola is told when you do", the promise printed
        # on the patient's Family access screen.
        #
        # `caregiver_alert_filter` is the application's ONE definition of this
        # rule and already carves out the same two types. The policy mirrors it
        # rather than restating it, so the database backstop and the query
        # filter cannot drift into disagreeing about what a caregiver may read.
        # Imported inside the function: app.models imports back through
        # app.db.database, and a module-level import would close that cycle.
        from app.models.caregiver import ACCESS_NOTICE_TYPES

        notices = ", ".join(f"'{t}'" for t in ACCESS_NOTICE_TYPES)
        return (
            "EXISTS (SELECT 1 FROM caregiver_links cl_alert "
            "JOIN patients p_alert ON p_alert.id = cl_alert.patient_id "
            "WHERE cl_alert.id = caregiver_alerts.caregiver_link_id "
            "AND cl_alert.patient_id = caregiver_alerts.patient_id "
            f"AND cl_alert.caregiver_user_id = {user_setting}::int "
            "AND (cl_alert.is_active IS TRUE "
            f"OR caregiver_alerts.alert_type IN ({notices})) "
            f"AND p_alert.clinic_id = {setting}::int "
            "AND p_alert.enrollment_status = 'active')"
        )
    raise ValueError(f"Unsupported recipient-scoped RLS table: {table}")


def _recipient_scoped_policy_sql(table: str, *, strict: bool | None = None) -> list[str]:
    if table not in RLS_RECIPIENT_SCOPED_TABLES:
        raise ValueError(f"Unsupported recipient-scoped RLS table: {table}")
    policy = f"{table}_{_RECIPIENT_SCOPED_POLICY_SUFFIX}"
    setting = f"NULLIF(current_setting('{RLS_SETTING}', true), '')"
    user_setting = f"NULLIF(current_setting('{RLS_USER_SETTING}', true), '')"
    scoped = _recipient_scoped_condition(table)
    if strict is None:
        strict = strict_rls_enabled()
    if strict:
        cond = (
            f"current_setting('{RLS_BYPASS_SETTING}', true) = 'on' "
            f"OR ({setting} IS NOT NULL AND {user_setting} IS NOT NULL AND {scoped})"
        )
    else:
        # Backwards-compatible rollout: an unset clinic retains the historical
        # allow-all behavior until strict mode is enabled. Once clinic context
        # exists, an unset recipient never widens visibility.
        cond = f"{setting} IS NULL OR ({user_setting} IS NOT NULL AND {scoped})"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {policy} ON {table}",
        f"CREATE POLICY {policy} ON {table} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


def apply_recipient_scoped_rls_policies(bind: Engine | Connection) -> list[str]:
    """Apply recipient + subject clinic isolation to notification surfaces."""
    if bind.dialect.name != "postgresql":
        logger.debug("[RLS] dialect=%s -> skipping recipient-scoped", bind.dialect.name)
        return []

    applied: list[str] = []

    def _run(conn: Connection) -> None:
        required = {
            "patients",
            "caregiver_links",
            "doctor_clinic_memberships",
            "nurse_visits",
        }
        existing = {
            table
            for table in required
            if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is not None
        }
        if existing != required:
            logger.debug("[RLS] recipient policy dependencies absent -> skip")
            return
        for table in RLS_RECIPIENT_SCOPED_TABLES:
            if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
                continue
            for stmt in _recipient_scoped_policy_sql(table):
                conn.execute(text(stmt))
            applied.append(table)

    if isinstance(bind, Engine):
        with bind.begin() as conn:
            _run(conn)
    else:
        _run(bind)
    if applied:
        logger.info("[RLS] enabled recipient-scoped isolation on: %s", ", ".join(applied))
    return applied


def drop_all_rls_policies(bind: Engine | Connection) -> list[str]:
    """Idempotently drop every RLS policy this module manages (both the Stage-1/2
    clinic-isolation family and the Stage-3 patient-scoped family). Postgres-only;
    no-op elsewhere.

    Symmetric teardown for apply_rls_policies + apply_patient_scoped_rls_policies.
    It exists because SQLAlchemy's ``Base.metadata.drop_all()`` has no knowledge of
    RLS policies: the patient-scoped policies reference the ``patients`` table from
    tables that have NO ForeignKey to it (patient_allergies, patient_consent_records),
    so SQLAlchemy does not order those tables before ``patients`` and
    ``DROP TABLE patients`` fails on the lingering cross-table dependency. Dropping
    the policies first removes that dependency. RLS enable/force state is left
    untouched (a subsequent DROP TABLE clears it; a re-apply re-asserts it).

    Returns the list of policies dropped (empty on non-Postgres).
    """
    dialect = bind.dialect.name
    if dialect != "postgresql":
        logger.debug("[RLS] dialect=%s -> skipping policy drop (Postgres-only)", dialect)
        return []

    from app.db.native_media_rls import drop_native_media_policies
    from app.db.source_permission_rls import drop_source_permission_policies

    drop_native_media_policies(bind)
    drop_source_permission_policies(bind)
    dropped: list[str] = []

    def _run(conn: Connection) -> None:
        families = (
            (RLS_TABLES, _POLICY_SUFFIX),
            (RLS_PATIENT_SCOPED_TABLES, _PATIENT_SCOPED_POLICY_SUFFIX),
            (RLS_JOB_SCOPED_TABLES, _JOB_SCOPED_POLICY_SUFFIX),
            (RLS_RECIPIENT_SCOPED_TABLES, _RECIPIENT_SCOPED_POLICY_SUFFIX),
            (RLS_PATIENT_CARE_SCOPED_TABLES, _PATIENT_CARE_POLICY_SUFFIX),
        )
        for tables, suffix in families:
            for table in tables:
                # DROP POLICY IF EXISTS still errors if the *table* is absent, so
                # guard on the table the same way the apply functions do.
                exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
                if exists is None:
                    continue
                policy = f"{table}_{suffix}"
                conn.execute(text(f"DROP POLICY IF EXISTS {policy} ON {table}"))
                dropped.append(policy)

    if isinstance(bind, Engine):
        with bind.begin() as conn:
            _run(conn)
    else:
        _run(bind)

    if dropped:
        logger.info("[RLS] dropped %d tenant-isolation policies", len(dropped))
    return dropped


# ---------------------------------------------------------------------------
# THE tenant-table definition and THE documented-exception list.
#
# Both used to exist twice, with DIFFERENT rules: /health counted a table as
# tenant-scoped if it had `clinic_id` OR `patient_id`, while the CI coverage
# gate looked only for `clinic_id`. Four tables added in the v1073-v1077 range
# (care_transition_packets, device_lifecycle_events, disclosure_grants,
# disclosure_access_log) carry patient_id and no plain clinic_id, so production
# counted them as unaccounted tenant tables and reported `status: degraded`
# while the gate stayed green and never mentioned them. A guard whose
# definition is narrower than the thing it guards cannot see what it misses.
#
# One definition, one list, imported by both. Adding a table with either column
# now fails the gate until it is policied or recorded here with a reason.
# ---------------------------------------------------------------------------
TENANT_COLUMNS: tuple[str, ...] = ("clinic_id", "patient_id")


def is_tenant_table(column_names) -> bool:
    """True if these columns make a table tenant-scoped.

    The single source of truth for /health and for the CI coverage gate.
    """
    cols = set(column_names)
    return any(c in cols for c in TENANT_COLUMNS)


RLS_DOCUMENTED_EXCEPTIONS: dict[str, str] = {
    "active_plan_mutex": "worker concurrency mutex; background sessions may have no clinic context",
    "ai_audit_logs": "patient-scoped audit evidence; app-layer access and hash-chain integrity are the primary controls",
    "ai_suggested_exercises": "cross-clinic admin-review queue; global review filters by status rather than one clinic",
    "baseline_assessments": "legacy patient clinical table pending patient-scoped RLS stage",
    "caregiver_observations": "caregiver observation surface pending patient-scoped RLS stage",
    "clinic_domains": "host-to-clinic resolution runs before request clinic context exists",
    "compliance_logs": "legacy patient compliance history pending patient-scoped RLS stage",
    "daily_log_history": "history table pending patient-scoped RLS stage",
    "daily_logs": "patient daily log table pending patient-scoped RLS stage",
    "doctor_actions": "doctor reputation/action log; non-patient cross-clinic surface",
    "doctor_clinic_memberships": "clinic membership lookup is required to resolve access before RLS context exists",
    "doctor_patient": "cross-clinic doctor-patient relationship table",
    "doctor_patient_assignment_events": "cross-clinic assignment history",
    "doctors": "doctor profile table read during identity/role resolution before clinic-scoped RLS context is safe",
    "doctor_reviews": "doctor reputation surface",
    "doctor_reward_ledger": "doctor reward ledger; non-patient reputation surface",
    "dpi_assessments": "legacy patient assessment table pending patient-scoped RLS stage",
    "exercise_session_results": "patient exercise session results pending patient-scoped RLS stage, as for progress_snapshots and daily_logs",
    "invite_tokens": "invite-token lookup precedes clinic membership",
    "mdt_case_access_requests": "cross-clinic MDT access workflow",
    "mdt_case_audit_events": "cross-clinic MDT audit workflow",
    "mdt_case_conferences": "MDT conferences can span clinics",
    "mdt_case_participants": "MDT participants can span clinics",
    "mdt_teams": "MDT teams can span clinics",
    "outcome_assessments": "legacy patient outcome table pending patient-scoped RLS stage",
    "patient_analytics_daily": "derived analytics table pending patient-scoped RLS stage",
    "patient_badges": "patient achievement table pending patient-scoped RLS stage",
    "patient_education_cards": "patient education table pending patient-scoped RLS stage",
    "patient_education_progress": "patient education progress table pending patient-scoped RLS stage",
    "patient_enrollment_events": "consulted during login/enrollment before request clinic context exists",
    "patient_goals": "patient goal table pending patient-scoped RLS stage",
    "patient_learning_stats": "patient education stats table pending patient-scoped RLS stage",
    "patient_vital_signs": "patient vitals table pending patient-scoped RLS stage",
    "pilot_study_participants": "cross-clinic admin research view",
    "plan_expiration": "plan lifecycle/audit table pending dedicated policy stage",
    "plan_lineage": "plan provenance/audit table pending dedicated policy stage",
    "point_transactions": "patient points ledger pending patient-scoped RLS stage",
    "progress_snapshots": "patient progress snapshot table pending patient-scoped RLS stage",
    "quarantined_uploads": "cross-clinic admin safety review queue",
    "safe_fallback_used_log": "plan-generation safety/audit table pending dedicated policy stage",
    "support_conversations": "cross-clinic support workflow isolated by support layer",
    # Territorial continuity is cross-organisation by design: app/models/territory.py
    # exists because "a patient may be treated 400km from where they live", so the
    # home patronage nurse and family doctor are in a different organisation from
    # the treating clinic. A clinic_id policy here would hide the assignment from
    # exactly the people it was created to inform. Same category as doctor_patient
    # and doctor_patient_assignment_events above.
    "territorial_assignment_events": "cross-organisation territorial assignment history",
    "territorial_assignments": "cross-organisation territorial responsibility; the home GP and patronage nurse are outside the treating clinic",
    "users": "identity table read during authentication before clinic-scoped RLS context is safe",
    # ── Added 2026-08-21 with the v1070-v1080 surface ─────────────────────
    # These carry patient_id (and in three cases a PAIR of clinic columns
    # rather than a single clinic_id), so they are tenant tables by the rule
    # above. Each is cross-ORGANISATION by construction: the row belongs to two
    # clinics at once, and a single-clinic predicate cannot express "visible to
    # either party" -- it would hide a handover from the very clinic it was
    # sent to. Same category as the mdt_case_* and territorial_* entries above.
    "care_transition_packets": "a handover belongs to TWO organisations (sender_clinic_id + receiver_clinic_id); a single-clinic policy would hide the packet from the receiving clinic, which is the entire point of sending it",
    "disclosure_grants": "cross-hospital disclosure authority names a disclosing AND a receiving clinic; enforcement is at the endpoint (caller must be the receiving organisation) plus assert_may_disclose, which checks trust, a live grant, the scope and the legal basis before any read",
    "disclosure_access_log": "the audit trail of the above; both parties must be able to reconcile who read what, so a single-clinic policy would defeat the audit it exists to provide",
    "device_lifecycle_events": "patient device event history; carries patient_id and no clinic column, so it belongs to the pending patient-scoped RLS stage alongside patient_vital_signs and progress_snapshots",
    "billing_rules": "effective-dated commercial policy; clinic_id is NULL for the platform-wide rule every clinic resolves against, so a clinic_id policy would hide the default from everyone and stop all reward calculation. Carries no patient data; access is restricted at the endpoint (platform admin only), not by tenancy",
}
