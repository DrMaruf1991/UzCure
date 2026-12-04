"""The v1205 migration installs exactly the runtime patient-care policy for
daily_log_reviews, in both strict and permissive modes (RC-029)."""

import importlib.util
from pathlib import Path

import pytest

from app.db import rls

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1205_daily_log_reviews.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1205_daily_log_reviews_frozen_check", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("strict", [True, False])
def test_the_migration_policy_is_the_runtime_policy(strict):
    assert _migration().policy_sql(strict=strict) == rls._patient_care_policy_sql("daily_log_reviews", strict=strict)


def test_the_review_table_is_policied_not_excepted():
    assert "daily_log_reviews" in rls.RLS_PATIENT_CARE_SCOPED_TABLES
    assert "daily_log_reviews" not in rls.RLS_DOCUMENTED_EXCEPTIONS
