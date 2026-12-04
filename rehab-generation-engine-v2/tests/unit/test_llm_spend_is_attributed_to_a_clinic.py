"""LLM spend must be attributable to the clinic that incurred it.

Migration v942 added `llm_usage_logs.clinic_id` with a foreign key and an index.
The ORM model never declared it, so SQLAlchemy omitted the column from every
INSERT and every usage row ever written has clinic_id NULL. The repo's own
schema-drift gate lists it under `_KNOWN_MIGRATION_ONLY_COLUMNS` — the drift was
known and tolerated.

The consequence is not cosmetic. Every provider key and credit pool is a single
global singleton, the daily budget is one global number that only logs, and the
only spend dimension present in the data is `provider`. One clinic could exhaust
the shared pool for every other clinic and no query could show it.

Historical rows stay NULL and are honestly unattributable; this pins that new
rows carry the tenant.
"""

from __future__ import annotations

import pathlib
import re

_BACKEND = pathlib.Path(__file__).resolve().parents[2]


def test_model_declares_the_column_the_migration_created():
    src = (_BACKEND / "app" / "models" / "llm_usage_log.py").read_text(encoding="utf-8")
    assert re.search(r"^\s*clinic_id\s*=\s*Column\(", src, re.M), (
        "llm_usage_logs.clinic_id exists in the database but not in the model, "
        "so every insert writes NULL and no spend is attributable"
    )


def test_writer_accepts_and_persists_the_clinic():
    from app.services.monitoring import log_llm_usage
    from unittest.mock import Mock

    db = Mock()
    log_llm_usage(db, provider="fixture", model="fixture", input_tokens=1,
                  output_tokens=2, latency_ms=3, estimated_cost_usd=.01, clinic_id=71)
    db.add.assert_called_once()
    assert db.add.call_args.args[0].clinic_id == 71
    db.commit.assert_called_once()
    db.rollback.assert_not_called()


def test_plan_generation_passes_its_clinic_on_success_and_on_failure():
    """Failed generations are billed too, and were the larger blind spot."""
    src = (
        _BACKEND / "app" / "features" / "plan_generation" / "jobs" / "worker.py"
    ).read_text(encoding="utf-8")
    assert "clinic_id=clinic_id" in src, "the worker must pass clinic_id through"
    assert "_clinic_id = cmd.clinic_id" in src, (
        "clinic_id must be captured from the command, which requires it"
    )
    assert src.count("_clinic_id,") >= 2, (
        "both the success and the failure usage recorders must receive the clinic"
    )
