"""The query the system actually ran, asserted — not the query we believe it ran.

`PubMedService.search()` already reports its own condition: every call returns a
`SearchAuditRecord` whose `full_query_string` is the exact term sent to PubMed.
Nothing asserted on it, so a query that had been intersected with
rehabilitation THREE times looked healthy from every other angle — the endpoint
returned 200, rows were written, the feed rendered, and the doctor got
cardiac-rehab papers.

These tests read that self-report back and assert on it, in both directions:

  * a DOCTOR's feed must not be narrowed to rehabilitation
  * the rehabilitation product (plan generation, EB ingestion) must still be

The second half matters as much as the first. `restrict_to_rehab` defaults to
True precisely so this change cannot alter what patients' plans are built from,
and a regression there would be silent.

No network: httpx is stubbed so the real query-building path runs and the audit
comes back, without touching NCBI.
"""

from datetime import datetime

import pytest

from app.services.rehab.pubmed_service import PubMedService


class _Resp:
    """Minimal httpx.Response stand-in: esearch with no hits."""

    def __init__(self):
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {"esearchresult": {"idlist": []}}


class _Client:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, *a, **k):
        return _Resp()


@pytest.fixture()
def captured(monkeypatch):
    """Run search() for real, minus the network. Returns the audit record."""
    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _Client)

    async def _fake_retry(client, url, params=None, **kw):
        return _Resp()

    import app.services.rehab.pubmed_service as mod

    monkeypatch.setattr(mod, "_aget_with_retry", _fake_retry)
    return mod


async def _audit_for(mod, **kwargs):
    svc = PubMedService(db=None)
    _articles, audit = await svc.search(**kwargs)
    return audit


REHAB_MARKERS = ("rehabilitation", "physical therapy")


class TestDoctorFeedIsNotNarrowedToRehab:
    @pytest.mark.asyncio
    async def test_cardiology_query_contains_no_rehab_clause(self, captured):
        audit = await _audit_for(
            captured,
            condition='"cardiology" OR "cardiac surgery"',
            intervention="",
            restrict_to_rehab=False,
            allow_widening=False,
        )
        q = audit.full_query_string.lower()
        assert "cardiology" in q and "cardiac surgery" in q
        for marker in REHAB_MARKERS:
            assert marker not in q, f"{marker!r} leaked into a doctor-feed query: {q}"

    @pytest.mark.asyncio
    async def test_no_empty_parentheses_when_intervention_is_blank(self, captured):
        """`AND ()` is a malformed PubMed term and returns nothing."""
        audit = await _audit_for(
            captured,
            condition='"radiology"',
            intervention="",
            restrict_to_rehab=False,
            allow_widening=False,
        )
        assert "()" not in audit.full_query_string, audit.full_query_string

    @pytest.mark.asyncio
    async def test_widening_does_not_reimpose_rehab(self, captured):
        """The widened fallback carried its own hardcoded rehab clause."""
        audit = await _audit_for(
            captured,
            condition='"cardiology"',
            intervention="",
            restrict_to_rehab=False,
            allow_widening=True,
        )
        assert audit.widening_applied is True
        q = audit.full_query_string.lower()
        for marker in REHAB_MARKERS:
            assert marker not in q, f"widening re-imposed {marker!r}: {q}"
        assert "()" not in audit.full_query_string

    @pytest.mark.asyncio
    async def test_guidelines_are_reachable_for_a_doctor(self, captured):
        audit = await _audit_for(
            captured,
            condition='"radiology"',
            intervention="",
            restrict_to_rehab=False,
            allow_widening=False,
        )
        assert "guideline[pt]" in audit.full_query_string


class TestEndToEndDoctorFeedQuery:
    """The exact query the ingestion worker builds, per specialty.

    This composes the same pieces `fetch_pubmed_for_doctor` does — domain_query
    + society_terms + search(restrict_to_rehab=False) — so it fails if any one
    of them regresses, not just the service in isolation.
    """

    @staticmethod
    async def _worker_query(mod, specialty):
        from app.services.specialty_domains import domain_query, society_terms

        condition = domain_query(specialty)
        societies = society_terms(specialty)
        if societies:
            condition = f"{condition} OR " + " OR ".join(
                f'"{s}"[Title/Abstract]' for s in societies
            )
        audit = await _audit_for(
            mod,
            condition=condition,
            intervention="",
            restrict_to_rehab=False,
            allow_widening=False,
        )
        return audit.full_query_string

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "specialty",
        [
            "cardiology",
            "radiology",
            "neuroradiology",
            "paediatric interventional cardiology",
            "oncology",
            "nephrology",
            "psychiatry",
            "general surgery",
        ],
    )
    async def test_no_specialty_is_rehab_locked(self, captured, specialty):
        q = await self._worker_query(captured, specialty)
        low = q.lower()
        for marker in REHAB_MARKERS:
            assert marker not in low, f"{specialty} query is rehab-locked: {q}"
        assert "()" not in q, q

    @pytest.mark.asyncio
    async def test_cardiologist_query_reaches_cardiac_surgery_and_esc(self, captured):
        q = await self._worker_query(captured, "cardiology")
        assert "cardiac surgery" in q.lower()
        assert '"ESC"[Title/Abstract]' in q  # acknowledged society, ORed not ANDed

    @pytest.mark.asyncio
    async def test_radiologist_query_reaches_the_named_societies(self, captured):
        q = await self._worker_query(captured, "radiology")
        for society in ("ESR", "RSNA", "ESGAR", "ASNR", "ESOR"):
            assert f'"{society}"[Title/Abstract]' in q, society

    @pytest.mark.asyncio
    async def test_a_rehab_doctor_still_gets_rehab(self, captured):
        """Switching the lock off must not remove rehab from the rehab doctor."""
        q = await self._worker_query(captured, "rehabilitation")
        assert "rehabilitation" in q.lower()


class TestRehabProductIsUnchanged:
    """Default behaviour must be byte-for-byte what patients' plans relied on."""

    @pytest.mark.asyncio
    async def test_default_still_restricts_to_rehab(self, captured):
        audit = await _audit_for(
            captured,
            condition="stroke",
            intervention="rehabilitation",
            allow_widening=False,
        )
        q = audit.full_query_string.lower()
        assert "(rehabilitation or physical therapy)" in q
        assert "(stroke)" in q and "(rehabilitation)" in q

    @pytest.mark.asyncio
    async def test_default_widening_still_restricts_to_rehab(self, captured):
        audit = await _audit_for(
            captured, condition="stroke", intervention="rehabilitation", allow_widening=True
        )
        assert audit.widening_applied is True
        assert "rehabilitation or physical therapy or exercise" in audit.full_query_string.lower()

    @pytest.mark.asyncio
    async def test_default_query_shape_is_preserved(self, captured):
        """Pin the exact primary-query shape the rehab product has always sent."""
        year = datetime.now().year
        audit = await _audit_for(
            captured,
            condition="stroke",
            intervention="rehabilitation",
            date_window_years=10,
            allow_widening=False,
        )
        assert audit.full_query_string == (
            "(stroke) AND (rehabilitation) AND (rehabilitation OR physical therapy) AND "
            "(systematic review[pt] OR randomized controlled trial[pt] OR meta-analysis[pt] "
            "OR practice guideline[pt] OR guideline[pt]) AND "
            f"humans[MeSH] AND {year - 10}:{year}[dp]"
        )
