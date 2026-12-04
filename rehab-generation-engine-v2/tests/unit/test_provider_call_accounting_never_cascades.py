"""No foreign key of a provider-call accounting table deletes its rows (ROOT-LEDGER S6).

Staging 2026-10-11 (staging-probes/S6/before.txt): `plan_generation_calls` held 14 rows of
1673 written, because `plan_generation_calls_generation_job_id_fkey` and `fk_plan_call_refresh`
were ON DELETE CASCADE and a patient's deletion cascades to its jobs. The migrated chain is
proven on PostgreSQL by tests/migrations/test_v1220_accounting_survives_job_deletion.py; this
guard runs without a database so a model edit that brings a cascade back fails every suite run.
"""
from __future__ import annotations

import pytest

from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall

ACCOUNTING = (PlanGenerationCall, RetrievalEmbeddingCall, LLMUsageLog)


@pytest.mark.parametrize("model", ACCOUNTING, ids=lambda m: m.__tablename__)
def test_no_accounting_foreign_key_cascades_a_delete(model):
    cascading = [
        f"{fk.parent.table.name}.{fk.parent.name} -> {fk.target_fullname}"
        for fk in model.__table__.foreign_keys
        if (fk.ondelete or "").upper() == "CASCADE"
    ]
    assert not cascading, f"deleting the referenced row would delete paid-call accounting: {cascading}"


def test_a_detached_call_row_references_no_job_and_records_its_erasure():
    table = PlanGenerationCall.__table__
    generated = str(table.c.generation_job_id.computed.sqltext)
    assert "'erased:'" in generated and "'eval:'" in generated
    assert "payload_erased_at" in table.c
