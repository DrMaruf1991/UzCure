from app.api.endpoints.doctor_workload import PatientRiskScore, _queue_priority


def test_queue_priority_uses_only_explicit_alert_priority():
    assert _queue_priority(1, "critical") == (4.0, "critical")
    assert _queue_priority(1, "high") == (3.0, "high")
    assert _queue_priority(2, None) == (2.0, "moderate")
    assert _queue_priority(0, None) == (1.0, "low")


def test_queue_priority_does_not_accept_derived_clinical_metrics():
    # The helper has no pain, adherence, lab, or inactivity inputs by design.
    assert _queue_priority(0, None) == (1.0, "low")


def test_workload_exposes_localizable_concern_code():
    patient = PatientRiskScore(
        patient_id=1,
        patient_name="Patient",
        risk_score=1,
        risk_level="low",
        unresolved_alerts=0,
        abnormal_labs=0,
        active_plan=False,
        top_concern="No active rehabilitation plan",
        top_concern_code="missing_plan",
    )

    assert patient.top_concern_code == "missing_plan"
    assert patient.top_concern_count == 0
