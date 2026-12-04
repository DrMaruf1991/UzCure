"""FROZEN for the migration chain (DD-9), copied from app/db/ledger_erasure.py on 2026-10-05.

Revisions load this file by path (alembic/versions/_frozen loader lines), never the live
application module, so a later change to app/db/ledger_erasure.py cannot change what an applied revision
did. Never edit: tests/migrations/test_no_new_migration_imports_live_app_code.py pins its
SHA-256. A revision that needs different SQL freezes a new file.
"""
"""Right-to-erasure for the immutable evidence ledger: pseudonymise, never delete.

WHY NOT DELETE
--------------
`evidence_ledger` is the tamper-evident audit row of every generated plan
(`trg_immutable_ledger`, v610). Its integrity facts are `plan_hash` and
`ledger_signature` -- an HMAC over `plan_hash` alone
(`ledger_writer._sign`) -- plus the signing key version, the model that wrote
the plan, the chain position and the sign-off that approved it. None of those
names the patient or states anything about their health. Deleting the row would
destroy the proof that a plan with that hash was generated, reviewed and
erased; keeping it whole kept the patient's medicines, rules, exercises, PMIDs
and review reasons after an Art. 17 request (E4-3).

So erasure EMPTIES the clinical columns below in place and stamps `erased_at`.
The signature still verifies against the retained `plan_hash`; nothing clinical
remains. The row stays linked to the retained, anonymised patient row exactly
as the retained `ai_audit_logs` rows are.

WHAT THE TRIGGER ALLOWS
-----------------------
Exactly one UPDATE shape: `erased_at` goes from NULL to a value, every listed
clinical column becomes NULL / empty, and every other column -- including any
column added later -- is byte-for-byte unchanged (`to_jsonb(NEW) - erasable =
to_jsonb(OLD) - erasable`). Any other UPDATE, a second erasure, and every DELETE
still raise `Evidence ledger is IMMUTABLE`. A new column is therefore immutable
by default; making it erasable needs a deliberate migration that re-installs
this function.
"""


from sqlalchemy import text

# Clinical content of a ledger row: medicines, drug-safety rules fired, the
# exercises and evidence chosen for this patient, review reasons, retrieval
# queries and verifier output. Order is irrelevant; the set is the contract.
LEDGER_CLINICAL_COLUMNS: tuple[str, ...] = (
    "guideline_pack_ids",
    "safety_rules_fired",
    "drug_verification",
    "drug_classes_checked",
    "unresolved_drugs",
    "us_api_available_drugs",
    "non_us_drugs_atc_only",
    "exercise_ids_prescribed",
    "exercises_removed_by_fortress",
    "registry_gaps_detected",
    "fortress_results",
    "doctor_review_reasons",
    "pubmed_queries",
    "confidence_scores",
    "api_sources_used",
    "constraint_violations",
    "pgx_alerts",
)

# NOT NULL columns take their empty value; the rest become NULL.
_EMPTY_VALUE = {
    "guideline_pack_ids": "'{}'",
    "safety_rules_fired": "'{}'",
    "drug_verification": "CAST('{}' AS json)",
}

ERASE_LEDGER_SQL = text(
    "UPDATE evidence_ledger SET erased_at = now(), "
    + ", ".join(f"{c} = {_EMPTY_VALUE.get(c, 'NULL')}" for c in LEDGER_CLINICAL_COLUMNS)
    + " WHERE patient_id = :pid AND erased_at IS NULL"
)

# The doctor's sign-off keeps who acted, how, on which plan hash and when; the
# clinical content of the review (edits, rationale, drugs, rules) is emptied.
SIGNOFF_CLINICAL_COLUMNS: tuple[str, ...] = (
    "edits_made",
    "edit_rationale",
    "yellow_flags_reviewed",
    "override_rules",
    "override_justification",
    "drug_alerts_reviewed",
    "drug_alert_actions",
)

ERASE_SIGNOFFS_SQL = text(
    "UPDATE doctor_signoffs SET "
    + ", ".join(f"{c} = NULL" for c in SIGNOFF_CLINICAL_COLUMNS)
    + " WHERE plan_id IN (SELECT plan_id FROM evidence_ledger WHERE patient_id = :pid)"
)

_ERASABLE_ARRAY = "ARRAY[" + ", ".join(f"'{c}'" for c in (*LEDGER_CLINICAL_COLUMNS, "erased_at")) + "]"

TRIGGER_FUNCTION_SQL = (
    """
CREATE OR REPLACE FUNCTION prevent_ledger_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    erasable text[] := """
    + _ERASABLE_ARRAY
    + """;
    col text;
    v jsonb;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.erased_at IS NULL AND NEW.erased_at IS NOT NULL
       AND (to_jsonb(NEW) - erasable) = (to_jsonb(OLD) - erasable) THEN
        FOREACH col IN ARRAY erasable LOOP
            CONTINUE WHEN col = 'erased_at';
            v := to_jsonb(NEW) -> col;
            IF v IS NOT NULL AND v NOT IN ('null'::jsonb, '[]'::jsonb, '{}'::jsonb) THEN
                RAISE EXCEPTION 'Evidence ledger is IMMUTABLE. An erasure may only empty clinical columns; % is not empty.', col;
            END IF;
        END LOOP;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Evidence ledger is IMMUTABLE. Cannot % rows.', TG_OP;
END;
$$
"""
)

# The v610 function, restored by the downgrade.
LEGACY_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION prevent_ledger_mutation() RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Evidence ledger is IMMUTABLE. Cannot % rows.', TG_OP;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


def install_ledger_erasure(connection) -> None:
    connection.execute(text(TRIGGER_FUNCTION_SQL))
    connection.execute(text("DROP TRIGGER IF EXISTS trg_immutable_ledger ON evidence_ledger"))
    connection.execute(
        text(
            "CREATE TRIGGER trg_immutable_ledger BEFORE UPDATE OR DELETE ON evidence_ledger "
            "FOR EACH ROW EXECUTE FUNCTION prevent_ledger_mutation()"
        )
    )


def remove_ledger_erasure(connection) -> None:
    connection.execute(text(LEGACY_TRIGGER_FUNCTION_SQL))
