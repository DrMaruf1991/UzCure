"""Diagnosis encryption and blind-index regression coverage."""

from __future__ import annotations

from cryptography.fernet import Fernet

from app.core.encryption import blind_index_field


def test_blind_index_is_normalized_deterministic_and_domain_separated(monkeypatch):
    monkeypatch.setenv("BLIND_INDEX_KEY_V1", Fernet.generate_key().decode())
    first = blind_index_field("  ACL   Tear ", context="rehab_plans.diagnosis")
    second = blind_index_field("acl tear", context="rehab_plans.diagnosis")
    other = blind_index_field("acl tear", context="another.field")
    assert first == second
    assert first != other
    assert first.startswith("v1:") and len(first) == 67
    assert "acl" not in first


def test_rehab_plan_syncs_the_blind_index(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setenv("BLIND_INDEX_KEY_V1", Fernet.generate_key().decode())
    from app.models.rehab_plan import RehabPlan

    plan = RehabPlan(diagnosis="ACL tear")
    assert plan.diagnosis_hash == blind_index_field("ACL tear", context="rehab_plans.diagnosis")


def test_all_migrated_diagnosis_and_phone_fields_use_encrypted_types():
    from app.models.baseline_assessment import BaselineAssessment
    from app.models.invite_token import InviteToken
    from app.models.mdt import MdtMember
    from app.models.rehab_plan import RehabPlan

    columns = [
        BaselineAssessment.primary_diagnosis,
        BaselineAssessment.diagnosis_icd10,
        BaselineAssessment.diagnosis_details,
        BaselineAssessment.secondary_diagnoses,
        InviteToken.diagnosis_hint,
        MdtMember.phone,
        RehabPlan.diagnosis,
        RehabPlan.diagnosis_icd_code,
        RehabPlan.diagnosis_stage,
    ]
    assert all(type(column.type).__name__.startswith("Encrypted") for column in columns)


def test_rehab_plan_patient_lineage_matches_the_database_invariant():
    from app.models.rehab_plan import RehabPlan

    column = RehabPlan.__table__.c.patient_id
    foreign_key = next(iter(column.foreign_keys))
    assert column.nullable is False
    assert foreign_key.ondelete == "CASCADE"


def test_blind_index_survives_fernet_key_rotation(monkeypatch):
    monkeypatch.setenv("BLIND_INDEX_KEY_V1", Fernet.generate_key().decode())
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    before = blind_index_field("ACL tear", context="rehab_plans.diagnosis")
    monkeypatch.setenv("ENCRYPTION_KEY_V1", Fernet.generate_key().decode())
    assert blind_index_field("ACL tear", context="rehab_plans.diagnosis") == before


def test_blind_index_uses_validated_settings_source(monkeypatch):
    from types import SimpleNamespace

    from app.core import config

    key = Fernet.generate_key().decode()
    monkeypatch.delenv("BLIND_INDEX_KEY_V1", raising=False)
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(BLIND_INDEX_KEY_V1=key))
    assert blind_index_field("ACL tear", context="rehab_plans.diagnosis").startswith("v1:")


def test_blind_index_test_fallback_is_a_valid_key(monkeypatch):
    from app.core import config

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("BLIND_INDEX_KEY_V1", raising=False)
    monkeypatch.setattr(config, "get_settings", lambda: (_ for _ in ()).throw(ValueError("unset")))
    assert len(blind_index_field("ACL tear", context="rehab_plans.diagnosis")) == 67


def test_migration_does_not_mistake_a_fernet_prefix_for_ciphertext(monkeypatch):
    import importlib.util
    from pathlib import Path

    monkeypatch.setenv("ENVIRONMENT", "test")
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("ENCRYPTION_KEY_V1", key)
    from app.core.encryption import FieldEncryption

    path = Path(__file__).parents[2] / "alembic/versions/v1060_encrypt_rehab_diagnosis.py"
    spec = importlib.util.spec_from_file_location("v1060_under_test", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    value = "gAAAA is a valid plaintext diagnosis prefix"
    assert migration._decrypt_if_ciphertext(value, FieldEncryption(key)) == (value, False)
