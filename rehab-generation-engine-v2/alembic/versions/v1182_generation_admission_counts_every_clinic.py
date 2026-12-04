"""v1182: the admission guard counts every clinic without a privileged owner (E4-1).

check_generation_admission counted plan_generation_jobs inside its own SECURITY
DEFINER body. That table has FORCE ROW LEVEL SECURITY, so the count saw every
clinic only when the owner was superuser or BYPASSRLS; the deploy's migration role
is neither (deploy/hetzner/bootstrap/db-roles.sh), so v1146 refused it, and the
first fix skipped the install: every deployed database answered the operator alert
guard_unavailable on every enqueue. The count now runs in
generation_admission_counts, a SECURITY DEFINER function that clears app.clinic_id
and sets app.bypass_rls for its own duration (every installed policy then admits
all rows) and puts the caller's values back before it returns. The scope check still
reads the caller's app.clinic_id, because check_generation_admission has no SET
clause.

SQL frozen here (DD-9); app/db/generation_admission.py installs the same text for
ORM-built test schemas (tests/migrations/test_generation_admission_sql_matches_v1182.py).

Revision ID: v1182_generation_admission_counts_every_clinic
Revises: v1181_plan_job_escalation_level
"""

import os

from alembic import op
from sqlalchemy import text
from sqlalchemy.engine import make_url

revision = "v1182_generation_admission_counts_every_clinic"
down_revision = "v1181_plan_job_escalation_level"
branch_labels = None
depends_on = None

COUNTS_SQL = "\nCREATE OR REPLACE FUNCTION public.generation_admission_counts(\n    target_clinic integer, OUT total_count bigint, OUT tenant_count bigint\n) LANGUAGE plpgsql VOLATILE SECURITY DEFINER\nSET search_path = pg_catalog, public\nAS $$\nDECLARE\n    caller_clinic text := current_setting('app.clinic_id', true);\n    caller_bypass text := current_setting('app.bypass_rls', true);\nBEGIN\n    PERFORM pg_catalog.set_config('app.clinic_id', '', true);\n    PERFORM pg_catalog.set_config('app.bypass_rls', 'on', true);\n    SELECT count(*), count(*) FILTER (WHERE clinic_id = target_clinic)\n      INTO total_count, tenant_count\n      FROM public.plan_generation_jobs WHERE status IN ('queued', 'running');\n    PERFORM pg_catalog.set_config('app.clinic_id', COALESCE(caller_clinic, ''), true);\n    PERFORM pg_catalog.set_config('app.bypass_rls', COALESCE(caller_bypass, ''), true);\nEND;\n$$\n"

CHECK_SQL = "\nCREATE OR REPLACE FUNCTION public.check_generation_admission(\n    target_clinic integer, global_limit integer, clinic_limit integer\n) RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER\nSET search_path = pg_catalog, public AS $$\nDECLARE total_count bigint; tenant_count bigint; configuration_status text;\nBEGIN\n    IF target_clinic IS NULL OR target_clinic <= 0\n       OR global_limit IS NULL OR global_limit <= 0\n       OR clinic_limit IS NULL OR clinic_limit <= 0 OR clinic_limit > global_limit THEN\n        RAISE EXCEPTION 'Invalid generation admission configuration' USING ERRCODE = '22023';\n    END IF;\n    -- Privileged maintenance/test callers already have global visibility. A\n    -- restricted API caller must name its bound clinic; bypass_rls is ignored.\n    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = session_user\n                   AND (rolsuper OR rolbypassrls))\n       AND current_setting('app.clinic_id', true) IS DISTINCT FROM target_clinic::text THEN\n        RAISE EXCEPTION 'Generation admission scope mismatch' USING ERRCODE = '42501';\n    END IF;\n    PERFORM pg_catalog.pg_advisory_xact_lock(20261001, 114600);\n    configuration_status := public.generation_admission_configuration(global_limit, clinic_limit);\n    IF configuration_status <> 'configured' THEN RETURN configuration_status; END IF;\n    -- VOLATILE + a distinct SELECT after the wait observes the prior winner's\n    -- commit under READ COMMITTED. Never use SKIP LOCKED for admission counts.\n    SELECT c.total_count, c.tenant_count INTO total_count, tenant_count\n      FROM public.generation_admission_counts(target_clinic) c;\n    IF total_count >= global_limit THEN RETURN 'global_full'; END IF;\n    IF tenant_count >= clinic_limit THEN RETURN 'clinic_full'; END IF;\n    RETURN 'available';\nEND;\n$$\n"

# check_generation_admission as v1146 installed it (restored by the downgrade).
V1146_CHECK_SQL = "\nCREATE OR REPLACE FUNCTION public.check_generation_admission(\n    target_clinic integer, global_limit integer, clinic_limit integer\n) RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER\nSET search_path = pg_catalog, public AS $$\nDECLARE total_count bigint; tenant_count bigint; configuration_status text;\nBEGIN\n    IF target_clinic IS NULL OR target_clinic <= 0\n       OR global_limit IS NULL OR global_limit <= 0\n       OR clinic_limit IS NULL OR clinic_limit <= 0 OR clinic_limit > global_limit THEN\n        RAISE EXCEPTION 'Invalid generation admission configuration' USING ERRCODE = '22023';\n    END IF;\n    -- Privileged maintenance/test callers already have global visibility. A\n    -- restricted API caller must name its bound clinic; bypass_rls is ignored.\n    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = session_user\n                   AND (rolsuper OR rolbypassrls))\n       AND current_setting('app.clinic_id', true) IS DISTINCT FROM target_clinic::text THEN\n        RAISE EXCEPTION 'Generation admission scope mismatch' USING ERRCODE = '42501';\n    END IF;\n    PERFORM pg_catalog.pg_advisory_xact_lock(20261001, 114600);\n    configuration_status := public.generation_admission_configuration(global_limit, clinic_limit);\n    IF configuration_status <> 'configured' THEN RETURN configuration_status; END IF;\n    -- VOLATILE + a distinct SELECT after the wait observes the prior winner's\n    -- commit under READ COMMITTED. Never use SKIP LOCKED for admission counts.\n    SELECT count(*), count(*) FILTER (WHERE clinic_id = target_clinic)\n      INTO total_count, tenant_count\n      FROM public.plan_generation_jobs WHERE status IN ('queued', 'running');\n    IF total_count >= global_limit THEN RETURN 'global_full'; END IF;\n    IF tenant_count >= clinic_limit THEN RETURN 'clinic_full'; END IF;\n    RETURN 'available';\nEND;\n$$\n"


def _grant_to_the_api_role(bind) -> None:
    url = os.environ.get("APP_DATABASE_URL", "")
    if not url:
        return
    role = make_url(url).username
    if not role:
        raise ValueError("APP_DATABASE_URL must name the API role")
    quote = bind.dialect.identifier_preparer.quote
    bind.execute(text("REVOKE ALL ON SCHEMA generation_operations FROM " + quote(role)))
    bind.execute(text("REVOKE ALL ON generation_operations.admission_config FROM " + quote(role)))
    bind.execute(text(
        "GRANT EXECUTE ON FUNCTION public.generation_admission_configuration(integer,integer) TO "
        + quote(role)))
    bind.execute(text(
        "GRANT EXECUTE ON FUNCTION public.check_generation_admission(integer,integer,integer) TO "
        + quote(role)))


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # A database whose migration role skipped v1146 (976d3a2's E4-1 fix) has no
    # guard at all: create the private configuration schema first.
    bind.execute(text("\nCREATE SCHEMA IF NOT EXISTS generation_operations;\nREVOKE ALL ON SCHEMA generation_operations FROM PUBLIC;\nCREATE TABLE IF NOT EXISTS generation_operations.admission_config (\n    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),\n    global_limit integer NOT NULL CHECK (global_limit > 0),\n    clinic_limit integer NOT NULL CHECK (clinic_limit > 0 AND clinic_limit <= global_limit)\n);\nREVOKE ALL ON generation_operations.admission_config FROM PUBLIC;\nCREATE OR REPLACE FUNCTION public.generation_admission_configuration(\n    expected_global integer, expected_clinic integer\n) RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER\nSET search_path = pg_catalog, public AS $$\nDECLARE authoritative_global integer; authoritative_clinic integer;\nBEGIN\n    SELECT global_limit, clinic_limit INTO authoritative_global, authoritative_clinic\n      FROM generation_operations.admission_config WHERE singleton;\n    IF NOT FOUND THEN RETURN 'not_configured'; END IF;\n    IF expected_global IS DISTINCT FROM authoritative_global\n       OR expected_clinic IS DISTINCT FROM authoritative_clinic THEN\n        RETURN 'configuration_mismatch';\n    END IF;\n    RETURN 'configured';\nEND;\n$$;\nREVOKE ALL ON FUNCTION public.generation_admission_configuration(integer,integer) FROM PUBLIC;\n"))
    bind.execute(text(COUNTS_SQL))
    bind.execute(text(CHECK_SQL))
    bind.execute(text("REVOKE ALL ON FUNCTION public.generation_admission_counts(integer) FROM PUBLIC"))
    bind.execute(text(
        "REVOKE ALL ON FUNCTION public.check_generation_admission(integer,integer,integer) FROM PUBLIC"))
    _grant_to_the_api_role(bind)


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    bind.execute(text(V1146_CHECK_SQL))
    bind.execute(text("DROP FUNCTION IF EXISTS public.generation_admission_counts(integer)"))
