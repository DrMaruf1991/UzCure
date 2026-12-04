"""Database authority for technical settlement events, never clinical approval."""

from sqlalchemy import text

FUNCTION = "public.enforce_generation_settlement_authority"
TRIGGER = "plan_generation_settlement_authority"

SQL = r"""
CREATE OR REPLACE FUNCTION public.enforce_generation_settlement_authority()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE privileged boolean;
BEGIN
    IF (TG_OP <> 'INSERT' AND OLD.event_type = 'historical_dispatch_settled')
       OR (TG_OP <> 'DELETE' AND NEW.event_type = 'historical_dispatch_settled') THEN
        SELECT r.rolsuper OR r.rolbypassrls INTO privileged
          FROM pg_catalog.pg_roles r WHERE r.rolname = current_user;
        IF NOT coalesce(privileged, false) THEN
            RAISE EXCEPTION 'privileged PostgreSQL operator required for historical settlement'
                USING ERRCODE = '42501';
        END IF;
        IF TG_OP <> 'INSERT' THEN
            RAISE EXCEPTION 'historical settlement events are append-only'
                USING ERRCODE = '42501';
        END IF;
        NEW.settlement_db_role := current_user;
        NEW.settlement_session_role := session_user;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    -- Ordinary application events cannot pre-stage an authority marker.
    NEW.settlement_db_role := NULL;
    NEW.settlement_session_role := NULL;
    RETURN NEW;
END;
$$
"""


def install_generation_settlement_authority(connection):
    if connection.dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL settlement authority required")
    connection.execute(text(SQL))
    connection.execute(text("REVOKE ALL ON FUNCTION " + FUNCTION + "() FROM PUBLIC"))
    connection.execute(
        text("DROP TRIGGER IF EXISTS " + TRIGGER + " ON public.plan_generation_events")
    )
    connection.execute(
        text(
            "CREATE TRIGGER "
            + TRIGGER
            + " BEFORE INSERT OR UPDATE OR DELETE ON public.plan_generation_events FOR EACH ROW EXECUTE FUNCTION "
            + FUNCTION
            + "()"
        )
    )


def remove_generation_settlement_authority(connection):
    connection.execute(
        text("DROP TRIGGER IF EXISTS " + TRIGGER + " ON public.plan_generation_events")
    )
    connection.execute(text("DROP FUNCTION IF EXISTS " + FUNCTION + "()"))
