"""v1228 installs exactly the runtime patient-care policy for patient_clinical_entries.

Host gate on candidate 47 (e7106903, 2026-10-18): tests/features/rls/test_rls_clinic_id_coverage.py
refused the new clinic_id table without a policy (a clinician's statements would have been readable
across the clinic once RLS goes strict). The table now carries the patient-care scope: the patient
and an actively assigned doctor, within the clinic.
"""
import importlib.util
from pathlib import Path

import pytest

from app.db import rls

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1228_patient_clinical_entries.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1228_policy_frozen_check", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("strict", [True, False])
def test_the_migration_policy_is_the_runtime_policy(strict):
    assert _migration().policy_sql(strict=strict) == rls._patient_care_policy_sql("patient_clinical_entries", strict=strict)


def test_the_statements_table_is_policied_not_excepted():
    assert "patient_clinical_entries" in rls.RLS_PATIENT_CARE_SCOPED_TABLES
    assert "patient_clinical_entries" not in rls.RLS_DOCUMENTED_EXCEPTIONS
