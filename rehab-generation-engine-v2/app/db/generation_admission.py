"""Narrow authoritative queue-capacity access; no clinical rows leave the function."""

from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.engine import make_url

LOCK_NAMESPACE = 20261001
LOCK_ID = 114600
FUNCTION = "public.check_generation_admission"

# The count runs in its own SECURITY DEFINER function that, for its own duration,
# clears app.clinic_id and sets app.bypass_rls, so every installed policy
# (permissive: no clinic; strict and the API context guard: bypass) admits every
# clinic's rows, then puts the caller's values back. So the owner needs neither
# SUPERUSER nor BYPASSRLS (E4-1): the deploy's migration role installs it, and the
# scope check in check_generation_admission still reads the CALLER's
# app.clinic_id. (A function SET clause would restore them by itself, but a
# non-superuser may not attach a custom setting to a function: measured on
# PostgreSQL 16, "permission denied to set parameter app.clinic_id".) On an
# error the caller's savepoint or transaction rollback restores both.
COUNTS_SQL = """
CREATE OR REPLACE FUNCTION public.generation_admission_counts(
    target_clinic integer, OUT total_count bigint, OUT tenant_count bigint
) LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    caller_clinic text := current_setting('app.clinic_id', true);
    caller_bypass text := current_setting('app.bypass_rls', true);
BEGIN
    PERFORM pg_catalog.set_config('app.clinic_id', '', true);
    PERFORM pg_catalog.set_config('app.bypass_rls', 'on', true);
    SELECT count(*), count(*) FILTER (WHERE clinic_id = target_clinic)
      INTO total_count, tenant_count
      FROM public.plan_generation_jobs WHERE status IN ('queued', 'running');
    PERFORM pg_catalog.set_config('app.clinic_id', COALESCE(caller_clinic, ''), true);
    PERFORM pg_catalog.set_config('app.bypass_rls', COALESCE(caller_bypass, ''), true);
END;
$$
"""

SQL = """
CREATE OR REPLACE FUNCTION public.check_generation_admission(
    target_clinic integer, global_limit integer, clinic_limit integer
) RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE total_count bigint; tenant_count bigint; configuration_status text;
BEGIN
    IF target_clinic IS NULL OR target_clinic <= 0
       OR global_limit IS NULL OR global_limit <= 0
       OR clinic_limit IS NULL OR clinic_limit <= 0 OR clinic_limit > global_limit THEN
        RAISE EXCEPTION 'Invalid generation admission configuration' USING ERRCODE = '22023';
    END IF;
    -- Privileged maintenance/test callers already have global visibility. A
    -- restricted API caller must name its bound clinic; bypass_rls is ignored.
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = session_user
                   AND (rolsuper OR rolbypassrls))
       AND current_setting('app.clinic_id', true) IS DISTINCT FROM target_clinic::text THEN
        RAISE EXCEPTION 'Generation admission scope mismatch' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(20261001, 114600);
    configuration_status := public.generation_admission_configuration(global_limit, clinic_limit);
    IF configuration_status <> 'configured' THEN RETURN configuration_status; END IF;
    -- VOLATILE + a distinct SELECT after the wait observes the prior winner's
    -- commit under READ COMMITTED. Never use SKIP LOCKED for admission counts.
    SELECT c.total_count, c.tenant_count INTO total_count, tenant_count
      FROM public.generation_admission_counts(target_clinic) c;
    IF total_count >= global_limit THEN RETURN 'global_full'; END IF;
    IF tenant_count >= clinic_limit THEN RETURN 'clinic_full'; END IF;
    RETURN 'available';
END;
$$
"""


CONFIG_SQL = """
CREATE SCHEMA IF NOT EXISTS generation_operations;
REVOKE ALL ON SCHEMA generation_operations FROM PUBLIC;
CREATE TABLE IF NOT EXISTS generation_operations.admission_config (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    global_limit integer NOT NULL CHECK (global_limit > 0),
    clinic_limit integer NOT NULL CHECK (clinic_limit > 0 AND clinic_limit <= global_limit)
);
REVOKE ALL ON generation_operations.admission_config FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.generation_admission_configuration(
    expected_global integer, expected_clinic integer
) RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE authoritative_global integer; authoritative_clinic integer;
BEGIN
    SELECT global_limit, clinic_limit INTO authoritative_global, authoritative_clinic
      FROM generation_operations.admission_config WHERE singleton;
    IF NOT FOUND THEN RETURN 'not_configured'; END IF;
    IF expected_global IS DISTINCT FROM authoritative_global
       OR expected_clinic IS DISTINCT FROM authoritative_clinic THEN
        RETURN 'configuration_mismatch';
    END IF;
    RETURN 'configured';
END;
$$;
REVOKE ALL ON FUNCTION public.generation_admission_configuration(integer,integer) FROM PUBLIC;
"""


def configure_generation_admission(connection, *, global_limit, clinic_limit):
    """Operator-only provisioning of measured limits; never called at API startup."""
    if type(global_limit) is not int or type(clinic_limit) is not int or not 0 < clinic_limit <= global_limit:
        raise ValueError("Explicit positive measured capacity limits are required")
    privileged = connection.execute(text(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
    )).scalar_one()
    if not privileged:
        raise PermissionError("Admission configuration requires the privileged operator role")
    connection.execute(text("SELECT pg_advisory_xact_lock(:namespace,:key)"),
                       {"namespace": LOCK_NAMESPACE, "key": LOCK_ID})
    connection.execute(text("""INSERT INTO generation_operations.admission_config
        (singleton,global_limit,clinic_limit) VALUES (true,:global_limit,:clinic_limit)
        ON CONFLICT(singleton) DO UPDATE SET global_limit=EXCLUDED.global_limit,
        clinic_limit=EXCLUDED.clinic_limit"""),
        {"global_limit": global_limit, "clinic_limit": clinic_limit})


def install_generation_admission(connection) -> bool:
    """Install the admission guard (the same SQL as alembic v1182); returns whether it ran.

    Any role that owns the schema installs it: the count scopes itself (COUNTS_SQL),
    so the deploy's migration role, neither superuser nor BYPASSRLS, gets a working
    guard (E4-1). The first E4-1 fix skipped the install for that role, which left
    every deployed database without a guard and every enqueue on the operator alert
    `guard_unavailable`.
    """
    if connection.dialect.name != "postgresql":
        return False
    connection.execute(text(CONFIG_SQL))
    connection.execute(text(COUNTS_SQL))
    connection.execute(text(SQL))
    connection.execute(
        text("REVOKE ALL ON FUNCTION public.generation_admission_counts(integer) FROM PUBLIC")
    )
    connection.execute(
        text(
            "REVOKE ALL ON FUNCTION public.check_generation_admission(integer,integer,integer) FROM PUBLIC"
        )
    )
    url = os.environ.get("APP_DATABASE_URL", "")
    if url:
        role = make_url(url).username
        if not role:
            raise ValueError("APP_DATABASE_URL must name the API role")
        quote = connection.dialect.identifier_preparer.quote
        connection.execute(text("REVOKE ALL ON SCHEMA generation_operations FROM " + quote(role)))
        connection.execute(text("REVOKE ALL ON generation_operations.admission_config FROM " + quote(role)))
        connection.execute(text("GRANT EXECUTE ON FUNCTION public.generation_admission_configuration(integer,integer) TO " + quote(role)))
        connection.execute(
            text(
                "GRANT EXECUTE ON FUNCTION public.check_generation_admission(integer,integer,integer) TO "
                + quote(role)
            )
        )
    return True


def remove_generation_admission(connection):
    if connection.dialect.name == "postgresql":
        connection.execute(
            text(
                "DROP FUNCTION IF EXISTS public.check_generation_admission(integer,integer,integer)"
            )
        )

        connection.execute(text("DROP FUNCTION IF EXISTS public.generation_admission_counts(integer)"))
        connection.execute(text("DROP FUNCTION IF EXISTS public.generation_admission_configuration(integer,integer)"))
        connection.execute(text("DROP TABLE IF EXISTS generation_operations.admission_config"))
        connection.execute(text("DROP SCHEMA IF EXISTS generation_operations"))
