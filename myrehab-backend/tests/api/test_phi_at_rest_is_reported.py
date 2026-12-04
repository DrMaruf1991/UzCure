"""Runtime PHI-at-rest audit regression coverage."""

from __future__ import annotations

from app.core import phi_at_rest as p


def test_nurse_visit_phi_is_encrypted_now():
    from app.models.nurse_visit import NurseVisit

    for col in ("patient_name", "patient_address", "notes", "vitals", "latitude", "longitude"):
        type_name = type(NurseVisit.__table__.c[col].type).__name__
        assert type_name.startswith("Encrypted"), f"nurse_visits.{col} is {type_name}"


def test_encrypted_float_round_trips_a_float():
    from app.core.encryption import EncryptedFloat

    encrypted_type = EncryptedFloat()
    ciphertext = encrypted_type.process_bind_param(41.311081, None)
    assert ciphertext is not None and ciphertext != "41.311081"
    assert encrypted_type.process_result_value(ciphertext, None) == 41.311081
    assert encrypted_type.process_bind_param(None, None) is None
    assert encrypted_type.process_result_value(None, None) is None


def test_the_audit_reports_complete_zero_debt_state():
    result = p.audit()
    assert result["checked"] > 10
    assert result["encrypted"] == result["checked"]
    assert result["plaintext"] == []
    assert result["ok"] is True


def test_the_audit_can_go_red_on_plaintext_phi():
    from sqlalchemy import Column, Integer, MetaData, String, Table

    metadata = MetaData()
    Table(
        "synthetic_patient_data",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("patient_name", String(200)),
    )
    result = p._audit_metadata(metadata)
    assert result["plaintext"] == ["synthetic_patient_data.patient_name"]
    assert result["ok"] is False


def test_plural_diagnoses_columns_are_audited():
    from sqlalchemy import Column, Integer, MetaData, String, Table

    metadata = MetaData()
    Table(
        "synthetic_assessments",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("secondary_diagnoses", String(500)),
    )
    result = p._audit_metadata(metadata)
    assert result["plaintext"] == ["synthetic_assessments.secondary_diagnoses"]


def test_hashes_and_booleans_are_not_flagged():
    for column in p.audit()["plaintext"]:
        assert not column.endswith("_hash")
        assert not column.endswith("_verified")


def test_every_exemption_carries_a_reason():
    for key, reason in p.REVIEWED_PLAINTEXT.items():
        assert "." in key
        assert len(reason) > 10


def test_health_publishes_the_condition():
    import inspect

    from app import main

    assert '"phi_at_rest"' in inspect.getsource(main)
