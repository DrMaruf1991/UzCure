"""No patient name, date of birth, phone, id or e-mail reaches an outbound evidence URL (audit R7).

Outbound literature terms are composed from assessor (model) output over the
case. De-identification keeps dates and cannot see every name, so the last
check is the egress guard: it refuses before any HTTP request and the
retriever fails closed. These tests drive the real query paths with only the
network stubbed and assert on the parameters that would have gone out.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from app.core.outbound_query_guard import patient_identity_scope, refusal_reason
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
    _intervention_for,
)
from app.services.rehab.pubmed_service import PubMedService

NAME = "Karimova Dilnoza Rustamovna"
DOB = "12.03.1958"
PHONE = "+998 90 123 45 67"
LEAKS = ("Karimov", "Dilnoza", "Rustamovna", "1958", "998", "123 45 67", "901234567", "@")


@pytest.mark.parametrize(
    "term",
    [
        "ischemic stroke",
        "spastic hemiparesis",
        "M17.0",
        "type 2 diabetes mellitus",
        "(baclofen OR tizanidine)",
        "heart failure ejection fraction <40%",
        "C5-C6 radiculopathy",
        "Guillain-Barre syndrome",
        "total knee arthroplasty; early mobilisation",
        '"cardiology" OR "European Society of Cardiology"[Title/Abstract]',
    ],
)
def test_clinical_terms_pass(term: str) -> None:
    with patient_identity_scope([NAME]):
        assert refusal_reason(term) is None


@pytest.mark.parametrize(
    "term,reason",
    [
        (f"stroke patient born {DOB}", "date"),
        ("stroke 1958-03-12", "date"),
        ("stroke 12 March 1958", "date"),
        (f"stroke call {PHONE}", "phone"),
        ("stroke 901234567", "id_number"),
        ("stroke AA1234567", "id_number"),
        ("stroke dilnoza.k@mail.uz", "character_outside_allowlist"),
        ("Ишемик инсульт", "character_outside_allowlist"),
        ("stroke #4471 ~x", "character_outside_allowlist"),
        ("Karimova stroke rehabilitation", "patient_identity"),
        ("stroke in karimovaga", "patient_identity"),
        ("Dilnoza hemiparesis", "patient_identity"),
    ],
)
def test_identifier_shapes_are_refused(term: str, reason: str) -> None:
    with patient_identity_scope([NAME]):
        assert refusal_reason(term) == reason


def test_identity_scope_ends_with_the_run() -> None:
    with patient_identity_scope([NAME]):
        assert refusal_reason("Dilnoza") == "patient_identity"
    assert refusal_reason("Dilnoza") is None


@pytest.fixture()
def outbound(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Capture every NCBI request's params; the network is never reached."""
    import app.services.rehab.pubmed_service as mod

    sent: list[dict] = []

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"esearchresult": {"idlist": []}}

    async def _fake(client, url, *, params):
        sent.append({"url": url, **dict(params)})
        return _Resp()

    monkeypatch.setattr(mod, "_aget_with_retry", _fake)
    return sent


def _leaked(sent: list[dict]) -> list[str]:
    # `email`/`tool`/`api_key` are NCBI's required operator contact params, not case text.
    blob = " ".join(str(v) for row in sent for k, v in row.items() if k not in ("email", "tool", "api_key"))
    return [token for token in LEAKS if token.lower() in blob.lower()]


@pytest.mark.parametrize(
    "condition",
    [f"stroke {NAME}", f"stroke born {DOB}", f"stroke phone {PHONE}", "stroke dilnoza@mail.uz"],
)
def test_pubmed_service_sends_nothing_for_identifiers(outbound, condition, caplog) -> None:
    caplog.set_level(logging.WARNING)
    with patient_identity_scope([NAME]):
        articles, audit = asyncio.run(PubMedService().search(condition, "exercise"))
    assert outbound == []
    assert articles == []
    assert audit.source == "egress_refused"
    assert audit.full_query_string == "" and audit.condition == ""
    # The refusal is logged by reason, never with the refused text.
    assert not [t for t in LEAKS if t.lower() in caplog.text.lower()]
    assert "outbound_query_refused" in caplog.text


def test_clean_condition_still_reaches_pubmed(outbound) -> None:
    with patient_identity_scope([NAME]):
        asyncio.run(PubMedService().search("ischemic stroke", "exercise"))
    assert outbound and "ischemic stroke" in outbound[0]["term"]
    assert not _leaked(outbound)


@pytest.mark.parametrize(
    "query",
    [
        EvidenceQuery(condition=f"{NAME} ischemic stroke", domain="exercise", intervention="gait training"),
        EvidenceQuery(condition="ischemic stroke", domain="exercise", intervention=f"gait training {DOB}"),
        EvidenceQuery(
            condition="ischemic stroke", domain="exercise", intervention="gait training",
            search_condition=f"stroke {PHONE}", search_intervention="gait training",
        ),
        EvidenceQuery(condition="ischemic stroke", domain="drug_interaction", drugs=(f"baclofen {PHONE}",)),
    ],
)
def test_retriever_fails_closed_and_sends_nothing(outbound, query) -> None:
    """The real retrieval path: model-authored question fields carrying PHI never leave."""
    with patient_identity_scope([NAME]):
        with pytest.raises(EvidenceUnavailable) as raised:
            asyncio.run(PubMedEvidenceRetriever()._search_pubmed(query, _intervention_for(query)))
    assert not _leaked(outbound), outbound
    assert "egress_refused" in str(raised.value)
    assert not [t for t in LEAKS if t.lower() in str(raised.value).lower()]


def test_drug_label_lookup_refuses_identifier(monkeypatch) -> None:
    from app.features.plan_generation.infrastructure import drug_label_source as mod

    sent: list = []

    async def transport(url, params):
        sent.append(dict(params))
        return 404, None

    source = mod.OpenFDADrugLabelSource(transport=transport)
    with patient_identity_scope([NAME]):
        sections, row = asyncio.run(source._sections_for(f"baclofen {NAME}", lookup_id="t"))
    assert sent == [] and sections == []
    assert row["outcome"] == "egress_refused" and row["physical_request"] is False
