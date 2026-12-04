"""A platform usage row (clinic NULL) is written as a system session even from
a web request, so the llm_usage_logs policy of v1132 accepts it (A-ISO-2).
The write-ahead leaf (D4) writes it; the request's own tenant survives."""

from __future__ import annotations

from app.db import rls_session


def test_platform_usage_is_written_outside_the_requests_tenant(monkeypatch):
    from app.services import llm_usage_ledger

    seen: list[tuple] = []

    class _Session:
        def __init__(self):
            seen.append((rls_session.get_current_clinic(), rls_session.get_web_scope()))

        def add(self, row):
            row.id = 1

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(llm_usage_ledger, "_session_factory", _Session)
    clinic_token = rls_session.set_current_clinic(3)
    scope_token = rls_session.set_web_scope(True)
    try:
        assert llm_usage_ledger._insert_pending("openai", "gpt-5.6-luna", {}) == 1
        assert seen == [(None, False)]
        assert rls_session.get_current_clinic() == 3, "the request's own tenant must survive"
        assert rls_session.get_web_scope() is True, "and so must its web scope"
    finally:
        rls_session.reset_web_scope(scope_token)
        rls_session.reset_current_clinic(clinic_token)
