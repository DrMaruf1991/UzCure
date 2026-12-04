"""A provider with no observed calls is unobserved, never healthy at 100 % uptime.

`_build_provider_summary` set `uptime_pct = 100.0 if calls == 0` and
`overall_uptime_pct = 100.0 if total_calls == 0`, so a configured provider that
made no call in the window - never reached, never measured - was reported
`healthy`, 100 % uptime, 0 % errors, and the admin panel's system uptime 100 %.
The engine side of the same class was the plan chain reporting no state at all;
it now reports its live dispatch gate with `provider_reachability: unverified`.
Absence of evidence must stay visible on every surface.

Driven through the real builder and the real panel handler with the existing
admin fakes (tests/api/test_admin_endpoints.py); no database or provider.
"""
from __future__ import annotations

from app.api.endpoints import admin
from tests.api.test_admin_endpoints import _FakeDB, _FakeLLMRouter, _FakeQuery


def _summary(monkeypatch, usage_rows, *, providers=("openai",), breakers=None):
    db = _FakeDB()

    def query(*args):
        return _FakeQuery(result=list(usage_rows) if len(args) == 6 else [])

    db.query = query
    monkeypatch.setattr(admin, "get_llm_router",
                        lambda: _FakeLLMRouter(providers=list(providers), circuit_breakers=breakers or {}))
    return admin._build_provider_summary(db=db, days=30)


def test_a_provider_with_no_calls_is_unobserved_not_healthy(monkeypatch):
    summary = _summary(monkeypatch, [])
    (item,) = summary.providers
    assert (item.status, item.calls, item.uptime_pct, item.error_rate_pct) == ("unobserved", 0, None, None)
    assert summary.overall_uptime_pct is None


def test_an_open_circuit_without_calls_is_still_degraded(monkeypatch):
    summary = _summary(monkeypatch, [], breakers={"openai": {"is_open": True}})
    (item,) = summary.providers
    assert (item.status, item.uptime_pct) == ("degraded", None)


def test_measured_calls_keep_their_measured_status(monkeypatch):
    summary = _summary(monkeypatch, [("openai", 10, 300.0, 0, 1000, 0.1)])
    (item,) = summary.providers
    assert (item.status, item.uptime_pct, item.error_rate_pct) == ("healthy", 100.0, 0.0)
    assert summary.overall_uptime_pct == 100.0
    summary = _summary(monkeypatch, [("openai", 10, 300.0, 2, 1000, 0.1)])
    assert summary.providers[0].status == "degraded"


def test_one_measured_provider_and_one_unobserved_report_each_truthfully(monkeypatch):
    summary = _summary(monkeypatch, [("openai", 4, 300.0, 0, 1000, 0.1)], providers=("openai", "router-b"))
    by_name = {item.provider: item for item in summary.providers}
    assert by_name["openai"].status == "healthy" and by_name["router-b"].status == "unobserved"
    assert summary.overall_uptime_pct == 100.0  # computed over the observed calls only


def test_the_panel_system_uptime_is_unknown_without_calls(monkeypatch):
    from app.api.endpoints.admin import (
        AIMetricsResponse,
        ClinicsOverviewResponse,
        ClinicsOverviewSummaryResponse,
    )

    db = _FakeDB()
    db.query = lambda *args: _FakeQuery(result=[])
    monkeypatch.setattr(admin, "get_llm_router", lambda: _FakeLLMRouter(providers=["openai"]))
    monkeypatch.setattr(admin, "_build_clinics_overview", lambda db, **kw: ClinicsOverviewResponse(
        summary=ClinicsOverviewSummaryResponse(total_clinics=0, active_clinics=0, total_patients=0,
                                               total_doctors=0, city_coverage=0), clinics=[]))
    monkeypatch.setattr(admin, "_build_ai_metrics", lambda db: AIMetricsResponse(
        plans_created=0, avg_confidence_pct=0.0, hallucination_rate_pct=0.0, avg_response_time_ms=0.0,
        active_model_version=None, model_versions=[]))

    response = admin.get_admin_overview(_=None, db=db)

    assert response.summary.system_uptime_pct is None
    assert [item.status for item in response.provider_status] == ["unobserved"]
