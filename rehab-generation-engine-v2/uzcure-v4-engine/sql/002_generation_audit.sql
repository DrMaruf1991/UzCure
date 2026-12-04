-- Staging/production migration for a PostgreSQL v4 store; run as its maintenance owner.
-- Digests refer to clinical artifacts in the controlled job store. No clinical prose enters this journal.
BEGIN;
SET LOCAL lock_timeout = '3s';
CREATE SCHEMA uzcure_generation_audit;
REVOKE ALL ON SCHEMA uzcure_generation_audit FROM PUBLIC;
CREATE TABLE uzcure_generation_audit.events (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    transaction_id bigint NOT NULL DEFAULT txid_current(),
    operation text NOT NULL,
    job_status text NOT NULL,
    stage text,
    artifact_sha256 text NOT NULL,
    evidence jsonb NOT NULL
);
CREATE INDEX generation_audit_job_events ON uzcure_generation_audit.events(job_id, sequence);
CREATE FUNCTION uzcure_generation_audit.deny_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Generation audit events are append-only' USING ERRCODE='55000';
END $$;
CREATE TRIGGER preserve_events BEFORE UPDATE OR DELETE OR TRUNCATE ON uzcure_generation_audit.events
FOR EACH STATEMENT EXECUTE FUNCTION uzcure_generation_audit.deny_history_change();
CREATE FUNCTION uzcure_generation_audit.capture() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    j jsonb;
    item_id text;
    source_status text;
    final_step jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        j := OLD.result; item_id := OLD.id; source_status := OLD.status;
    ELSE
        j := NEW.result; item_id := NEW.id; source_status := NEW.status;
    END IF;
    final_step := j->'steps'->-1;
    INSERT INTO uzcure_generation_audit.events
        (job_id, operation, job_status, stage, artifact_sha256, evidence)
    VALUES (item_id, TG_OP, source_status, final_step->>'name', encode(sha256(convert_to(j::text,'UTF8')),'hex'),
        jsonb_strip_nulls(jsonb_build_object(
            'step_count',jsonb_array_length(j->'steps'),
            'engine_version',j->>'engine_version',
            'failure_code',j#>>'{error,code}',
            'accounting',j->'accounting',
            'retrieval_counts',j->'evidence_report',
            'verification_pass_count',jsonb_array_length(j->'verification_passes'),
            'source_sha256',encode(sha256(convert_to(j->>'case','UTF8')),'hex'),
            'plan_sha256',encode(sha256(convert_to((j->'plan')::text,'UTF8')),'hex'),
            'doctor_review_count',jsonb_array_length(j->'review_items'),
            'withheld_count',jsonb_array_length(j->'withheld_items'))));
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION uzcure_generation_audit.capture() FROM PUBLIC;
CREATE TRIGGER journal_generation AFTER INSERT OR UPDATE OR DELETE ON public.uzcure_v4_jobs
FOR EACH ROW EXECUTE FUNCTION uzcure_generation_audit.capture();
COMMIT;
