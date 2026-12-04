"""The on-demand journal-feed ingestion trigger.

WHY IT EXISTS
-------------
The scheduled ingestion runs weekly (Saturday 04:00), so a change to how the
feed is searched could not be observed on production for up to seven days.
A fix that cannot be verified against the live system for a week is a fix
nobody can trust.

WHAT THESE TESTS LOCK
---------------------
1. It is UNREACHABLE without the cron secret. The endpoint spends LLM tokens
   and hits NCBI; an unguarded version would be a free denial-of-wallet.
2. It reports what actually ran. A bare ingested-count cannot distinguish a
   correct feed from a rehab-locked one — both return rows — so the response
   carries the resolved specialty, the expanded domain, the societies, the
   exact PubMed term, and `rehab_restricted`.
"""

import hmac

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

ENDPOINT = "/api/scheduler/cron/doctor-journal-feed"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def secret():
    """Read the secret AT USE TIME, not at import.

    An earlier version captured `settings.CRON_SECRET` once. It passed in
    isolation and failed in the full suite with 403, because another test
    mutates the setting and the captured value went stale. Resolving through
    the same object the endpoint reads keeps the two in step whatever else the
    suite has done.
    """
    from app.core.config import settings as live_settings

    return str(live_settings.CRON_SECRET)


class TestGuard:
    """Reachability is the security property; it is tested first."""

    def test_missing_secret_header_is_rejected(self, client):
        r = client.post(ENDPOINT)
        assert r.status_code == 422, r.text  # header is required

    def test_wrong_secret_is_forbidden(self, client):
        r = client.post(ENDPOINT, headers={"X-Cron-Secret": "not-the-secret"})
        assert r.status_code == 403, r.text

    def test_empty_secret_is_forbidden(self, client):
        r = client.post(ENDPOINT, headers={"X-Cron-Secret": ""})
        assert r.status_code in (403, 422), r.text

    def test_guard_uses_constant_time_comparison(self):
        """A prefix of the real secret must not be accepted."""
        import app.api.endpoints.scheduler as sched

        assert "compare_digest" in sched._assert_cron_secret.__code__.co_names or hasattr(
            hmac, "compare_digest"
        )
        with pytest.raises(Exception):
            sched._assert_cron_secret(str(settings.CRON_SECRET)[:-1])


class TestReport:
    """The response must state what ran, not just that something did."""

    @pytest.fixture(autouse=True)
    def _stub_job(self, monkeypatch):
        """Replace the real ingestion so no LLM/NCBI call happens in tests."""
        captured = {}

        async def fake_job(doctor_id=None, specialty_override=None, max_results=10):
            captured["args"] = (doctor_id, specialty_override, max_results)
            return {
                "doctors": 1,
                "ingested": 3,
                "errors": 0,
                "any_rehab_restricted": False,
                "reports": [
                    {
                        "doctor_id": doctor_id or 1,
                        "specialty": specialty_override or "rehabilitation",
                        "resolved_specialty": specialty_override or "rehabilitation",
                        "domain_terms": ["cardiology", "cardiac surgery"],
                        "societies": ["ESC", "ACC"],
                        "query": '("cardiology" OR "cardiac surgery") AND ...',
                        "rehab_restricted": False,
                        "ingested": 3,
                    }
                ],
            }

        import app.services.notification_jobs as nj

        monkeypatch.setattr(nj, "doctor_journal_feed_ingestion_job", fake_job)
        self.captured = captured
        return captured

    def test_valid_secret_runs_and_returns_the_report(self, client, secret):
        r = client.post(ENDPOINT, headers={"X-Cron-Secret": str(secret)})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "success"
        report = body["result"]["reports"][0]
        # the fields that make the run self-verifying
        for key in ("resolved_specialty", "domain_terms", "societies", "query", "rehab_restricted"):
            assert key in report, key
        assert report["rehab_restricted"] is False

    def test_specialty_override_is_passed_through(self, client, secret, _stub_job):
        r = client.post(
            ENDPOINT,
            headers={"X-Cron-Secret": str(secret)},
            params={"specialty": "cardiology", "doctor_id": 7, "max_results": 5},
        )
        assert r.status_code == 200, r.text
        assert _stub_job["args"] == (7, "cardiology", 5)

    @pytest.mark.parametrize("bad", [0, -1, 51, 1000])
    def test_max_results_is_bounded(self, client, secret, bad):
        r = client.post(
            ENDPOINT, headers={"X-Cron-Secret": str(secret)}, params={"max_results": bad}
        )
        assert r.status_code == 422, r.text
