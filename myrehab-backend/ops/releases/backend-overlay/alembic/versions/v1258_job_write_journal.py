"""Record the committed clinical-generation writes without copying clinical text."""
from alembic import op

revision = "v1258_job_write_journal"
down_revision = "v1257_generation_event_integrity"
branch_labels = None
depends_on = None

# Only named operational columns can enter the journal. Ciphertext is hashed in PostgreSQL.
SOURCES = {
    "plan_generation_jobs": {
        "job": "id", "kind": "job", "columns":
        "request_hash status error_code verdict plan_id approved_at approved_by_id rejected_at edit_count "
        "attempt_count failure_class outcome generation_strategy completed_at",
        "blobs": "request_payload result_json original_result_json", "codes": "error_code failure_class",
    },
    "plan_generation_request_receipts": {
        "job": "job_id", "kind": "request_receipt", "columns": "client_request_hash request_hash key_sha256",
    },
    "plan_job_revisions": {
        "job": "job_id", "kind": "revision", "columns": "id revision recorded_by recorded_at", "blobs": "result_json",
    },
    "plan_generation_calls": {
        "job": "generation_job_id", "kind": "provider_call", "columns":
        "id attempt_no stage call_index provider model started_at ended_at outcome input_tokens cached_tokens "
        "output_tokens reasoning_tokens latency_ms estimated_cost_usd error_class call_reason fallback_reason "
        "provider_refusal prompt_sha contract_hash result_consumed wire_reserved usage_basis",
        "blobs": "request_json response_json", "codes": "error_class call_reason fallback_reason provider_refusal",
    },
    "plan_activation_receipts": {
        "job": "job_id", "kind": "activation_receipt", "columns":
        "plan_id doctor_id reviewed_edit_count activated_edit_count request_digest version_number approved_at "
        "delivered_at output_language unverified_approved_sha256",
    },
}


def _install_source(table, source):
    kind = source["kind"]
    fields = source["columns"].split()
    blobs = source.get("blobs", "").split()
    codes = source.get("codes", "").split()
    job = source["job"]
    pairs = []
    for field in fields:
        value = f"NEW.{field}"
        if field in codes:
            value = f"CASE WHEN NEW.{field} ~ '^[a-zA-Z0-9_.:-]{{1,100}}$' THEN NEW.{field} WHEN NEW.{field} IS NOT NULL THEN 'unclassified' END"
        pairs.append(f"'{field}', {value}")
    pairs.extend(f"'{field}_ciphertext_sha256', encode(sha256(NEW.{field}), 'hex')" for field in blobs)
    if kind == "job":
        pairs.extend(["'previous_status', CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END",
                      "'previous_revision', CASE WHEN TG_OP = 'UPDATE' THEN OLD.edit_count END"])
    differing = " OR ".join(f"OLD.{field} IS DISTINCT FROM NEW.{field}" for field in fields + blobs + [job])
    op.execute(f"""
        CREATE FUNCTION public.journal_{table}() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE reason text;
        BEGIN
            IF NEW.{job} IS NULL THEN RETURN NEW; END IF;
            IF TG_OP = 'UPDATE' AND NOT ({differing}) THEN RETURN NEW; END IF;
            reason := '{kind}_' || lower(TG_OP);
            INSERT INTO public.plan_generation_write_journal(job_id, operation, facts)
            VALUES (NEW.{job}, reason, jsonb_strip_nulls(jsonb_build_object({', '.join(pairs)})));
            RETURN NEW;
        END $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION public.journal_{table}() FROM PUBLIC")
    columns = ", ".join(dict.fromkeys(fields + blobs + [job]))
    op.execute(f"""CREATE TRIGGER capture_generation_write AFTER INSERT OR UPDATE OF {columns}
                   ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.journal_{table}()""")


def upgrade():
    op.execute("""CREATE TABLE public.plan_generation_write_journal (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        job_id varchar(64) NOT NULL REFERENCES public.plan_generation_jobs(id) ON DELETE CASCADE
            DEFERRABLE INITIALLY DEFERRED,
        recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        transaction_id bigint NOT NULL DEFAULT txid_current(),
        operation varchar(40) NOT NULL,
        facts jsonb NOT NULL
    )""")
    op.execute("CREATE INDEX ix_generation_journal_job ON public.plan_generation_write_journal(job_id,id)")
    op.execute("REVOKE ALL ON public.plan_generation_write_journal FROM PUBLIC, myrehab_app")
    op.execute("""CREATE FUNCTION public.guard_generation_journal_origin() RETURNS trigger
                  LANGUAGE plpgsql SET search_path = pg_catalog AS $$
                  BEGIN
                      IF TG_OP = 'TRUNCATE' OR pg_trigger_depth() < 2 THEN
                          RAISE EXCEPTION 'Generation journal requires a source transaction' USING ERRCODE='55000';
                      END IF;
                      RETURN NEW;
                  END $$""")
    op.execute("""CREATE TRIGGER guard_generation_journal_insert BEFORE INSERT ON public.plan_generation_write_journal
                  FOR EACH ROW EXECUTE FUNCTION public.guard_generation_journal_origin()""")
    op.execute("""CREATE TRIGGER guard_generation_journal_truncate BEFORE TRUNCATE ON public.plan_generation_write_journal
                  FOR EACH STATEMENT EXECUTE FUNCTION public.guard_generation_journal_origin()""")
    op.execute("""CREATE TRIGGER guard_generation_write_journal BEFORE UPDATE OR DELETE
                  ON public.plan_generation_write_journal FOR EACH ROW
                  EXECUTE FUNCTION public.guard_generation_event_history()""")
    for table, source in SOURCES.items():
        _install_source(table, source)


def downgrade():
    _history().refuse_if_present(
        op.get_bind(), "plan_generation_write_journal", "TRUE",
        "Generation write history must be preserved; downgrade refused",
    )
    for table in SOURCES:
        op.execute(f"DROP TRIGGER capture_generation_write ON public.{table}")
        op.execute(f"DROP FUNCTION public.journal_{table}()")
    op.execute("DROP TABLE public.plan_generation_write_journal")
    op.execute("DROP FUNCTION public.guard_generation_journal_origin()")


def _history():
    """Use the chain's frozen, owner-checked history-preservation guard."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
