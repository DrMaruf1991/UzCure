-- Operator step (run as postgres) before the v2 boot migrations. v1146 and v1149 were applied on
-- this database by a superuser, so their guard objects belong to postgres; v2's chain (v1150
-- settlement authority, v1182 admission counts) redefines them as the deploy's migration role
-- myrehabadmin, the owner deploy/hetzner/bootstrap/db-roles.sh gives every application object.
-- One transaction; inverse: restore-guard-ownership.sql.
BEGIN;
ALTER SCHEMA generation_operations OWNER TO myrehabadmin;
ALTER TABLE generation_operations.admission_config OWNER TO myrehabadmin;
ALTER FUNCTION public.generation_admission_configuration(integer, integer) OWNER TO myrehabadmin;
ALTER FUNCTION public.check_generation_admission(integer, integer, integer) OWNER TO myrehabadmin;
ALTER FUNCTION public.enforce_generation_settlement_authority() OWNER TO myrehabadmin;
COMMIT;
