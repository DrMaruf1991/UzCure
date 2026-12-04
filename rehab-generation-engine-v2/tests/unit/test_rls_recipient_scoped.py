"""Static curation and SQL-shape gates for notification RLS Stage 4."""

import pytest

from app.db.rls import (
    RLS_DOCUMENTED_EXCEPTIONS,
    RLS_PATIENT_SCOPED_TABLES,
    RLS_RECIPIENT_SCOPED_TABLES,
    RLS_TABLES,
    _recipient_scoped_policy_sql,
)


def test_recipient_scoped_table_list_is_explicit_and_disjoint():
    assert RLS_RECIPIENT_SCOPED_TABLES == ("notifications", "caregiver_alerts")
    assert set(RLS_RECIPIENT_SCOPED_TABLES).isdisjoint(RLS_TABLES)
    assert set(RLS_RECIPIENT_SCOPED_TABLES).isdisjoint(RLS_PATIENT_SCOPED_TABLES)


def test_protected_surfaces_are_no_longer_documented_exceptions():
    assert "notifications" not in RLS_DOCUMENTED_EXCEPTIONS
    assert "caregiver_alerts" not in RLS_DOCUMENTED_EXCEPTIONS


def test_notifications_policy_requires_recipient_and_optional_subject_clinic():
    sql = " ".join(_recipient_scoped_policy_sql("notifications", strict=True))
    assert "notifications.user_id" in sql
    assert "app.user_id" in sql
    assert "p_recipient.user_id" in sql
    assert "dcm.doctor_user_id" in sql
    assert "cl_recipient.caregiver_user_id" in sql
    assert "nv_recipient.assigned_nurse_user_id" in sql
    assert "notifications.patient_id IS NULL OR EXISTS" in sql
    assert "p_subject.id = notifications.patient_id" in sql
    assert "p_subject.clinic_id" in sql
    assert "app.bypass_rls" in sql
    assert "IS NOT NULL AND" in sql


def test_caregiver_policy_requires_exact_active_link_patient_and_clinic():
    sql = " ".join(_recipient_scoped_policy_sql("caregiver_alerts", strict=True))
    assert "cl_alert.id = caregiver_alerts.caregiver_link_id" in sql
    assert "cl_alert.caregiver_user_id" in sql
    assert "cl_alert.patient_id = caregiver_alerts.patient_id" in sql
    assert "cl_alert.is_active IS TRUE" in sql
    assert "p_alert.clinic_id" in sql
    assert "p_alert.enrollment_status = 'active'" in sql


def test_recipient_policy_defaults_to_allow_when_unset(monkeypatch):
    monkeypatch.setattr("app.db.rls.strict_rls_enabled", lambda: False)
    sql = " ".join(_recipient_scoped_policy_sql("notifications"))
    assert "IS NULL OR" in sql
    assert "app.bypass_rls" not in sql


def test_unknown_recipient_policy_table_is_rejected():
    with pytest.raises(ValueError, match="Unsupported recipient-scoped"):
        _recipient_scoped_policy_sql("users")
