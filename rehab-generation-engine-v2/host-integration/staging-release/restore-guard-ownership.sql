-- Exact inverse of align-guard-ownership.sql, for a rollback to the v1149 image.
BEGIN;
ALTER FUNCTION public.enforce_generation_settlement_authority() OWNER TO postgres;
ALTER FUNCTION public.check_generation_admission(integer, integer, integer) OWNER TO postgres;
ALTER FUNCTION public.generation_admission_configuration(integer, integer) OWNER TO postgres;
ALTER TABLE generation_operations.admission_config OWNER TO postgres;
ALTER SCHEMA generation_operations OWNER TO postgres;
COMMIT;
