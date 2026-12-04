from app.api.endpoints.outcomes import _compliance_summary


def test_compliance_summary_exposes_machine_readable_period_without_breaking_old_clients():
    summary = _compliance_summary(completed=6, total=7, period_days=7)

    assert summary == {
        "rate": 85.7,
        "completed": 6,
        "total": 7,
        "period_days": 7,
        "period": "7 days",
    }
