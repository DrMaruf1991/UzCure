"""SAF-A and SAF-B: a relevant safety domain is searched under its own concern, and its content is
closed only by retrieved evidence.

STAGING EVIDENCE (2026-10-10, engine 8cdc1a6; tests/fixtures/staging_20261010_safety_coverage.json,
live probes staging-probes/SAF-A and SAF-B):
* SAF-A, 4/4 jobs: every relevant domain's question searched the case's rehabilitation topic.
  Hip 092c21f0: contraindications, interactions, medication precautions, adverse events, red flags
  and monitoring all searched "hip fracture AND rehabilitation exercise"; the concern ("Exertional
  SpO2 falls to 87%") existed only in the relevance reason, which no search reads. Nothing recorded
  or disclosed it: plan_safety_domains reported each domain `searched`.
* SAF-B: recommendation coverage closed a domain on any one verified claim. Stroke bdd24020: red
  flags SUPPORTED and decision-free on one record-supported claim citing no evidence; ARDS 100cedf4:
  monitoring and stop criteria the same. The external search contributed nothing and nobody knew.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.recommendation_coverage import build_coverage
from app.features.plan_generation.application.safety_domains import SAFETY_DOMAINS, plan_safety_domains

REPO = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((REPO / "tests/fixtures/staging_20261010_safety_coverage.json").read_text(encoding="utf-8"))
JOBS = ("092c21f0", "8b29f360", "bdd24020", "100cedf4")
TOPIC_NOT_SPECIFIC = "safety_domain_topic_not_specific"


def _topic(query):
    """The terms the retriever searches first (evidence_retriever._pubmed_query_forms), drugs aside."""
    def fold(value):
        return " ".join(str(value or "").split()).casefold()
    if fold(query.get("search_condition")):
        return fold(query.get("search_condition")), fold(query.get("search_intervention"))
    return fold(query.get("condition")), fold(query.get("intervention"))


# ── SAF-A ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("job", JOBS)
def test_recorded_domains_searched_another_questions_terms_are_recorded_and_disclosed(job):
    recorded = FIXTURE[job]
    searched, findings, audit = plan_safety_domains(
        {"safety_domain_relevance": recorded["safety_domain_relevance"]}, recorded["planned_queries"]
    )
    by_id = {q["query_id"]: q for q in recorded["planned_queries"]}
    topics: dict = {}
    for query_id, domain in searched.items():
        topics.setdefault(_topic(by_id[query_id]), []).append(domain)
    sharing = sorted(d for domains in topics.values() if len(domains) > 1 for d in domains)
    assert sharing, f"{job}: the recording has no shared topic; the replay proves nothing"
    rows = {row["safety_domain"]: row for row in audit}
    for domain in sharing:
        assert rows[domain].get("topic_shared_with"), (job, domain)
    disclosed = [f for f in findings if f["kind"] == TOPIC_NOT_SPECIFIC]
    assert len(disclosed) == 1, f"{job}: {sharing} shared one topic and nothing disclosed it"
    (finding,) = disclosed
    assert set(sharing) <= set(finding["paths"])
    assert all(finding["subjects"][d]["text"] for d in finding["paths"])


def _q(query_id, domain, condition, intervention):
    return {"query_id": query_id, "condition": condition, "intervention": intervention,
            "search_condition": condition, "search_intervention": intervention, "status": "REQUIRED",
            "need_state": "CLINICAL_EVIDENCE_GAP", "safety_domain": domain, "drugs": []}


def test_domains_searched_under_their_own_concern_are_not_flagged():
    relevance = [{"safety_domain": d, "relevant": d in {"red_flags_escalation", "monitoring"},
                  "origin_ids": ["fact-01"], "reason": f"reason for {d}"} for d in SAFETY_DOMAINS]
    queries = [
        _q("s1", "red_flags_escalation", "hip fracture", "oxygen desaturation"),
        _q("s2", "monitoring", "hip fracture", "orthostatic hypotension"),
        {**_q("e1", None, "hip fracture", "gait training"), "safety_domain": None},
    ]
    _, findings, audit = plan_safety_domains({"safety_domain_relevance": relevance}, queries)
    assert not [f for f in findings if f["kind"] == TOPIC_NOT_SPECIFIC]
    assert not any(row.get("topic_shared_with") for row in audit)
    # the same domain question repeating an exercise question's terms is flagged
    queries[0] = _q("s1", "red_flags_escalation", "hip fracture", "gait training")
    _, findings, audit = plan_safety_domains({"safety_domain_relevance": relevance}, queries)
    (finding,) = [f for f in findings if f["kind"] == TOPIC_NOT_SPECIFIC]
    assert finding["paths"] == ["red_flags_escalation"]
    assert next(r for r in audit if r["safety_domain"] == "red_flags_escalation").get("topic_shared_with") == ["query:e1"]


def test_the_assessor_is_told_each_domain_searches_its_own_concern():
    from app.features.plan_generation.application.llm_functions import ASSESS_PATIENT_CONTEXT_PROMPT

    text = " ".join(ASSESS_PATIENT_CONTEXT_PROMPT.split())
    assert "name THAT domain's concern for this Patient" in text
    assert "Two domains never search the same terms" in text


# ── SAF-B ──────────────────────────────────────────────────────────────────

def _replay(job):
    recorded = FIXTURE[job]
    sources = {}
    for row in recorded["recommendations"]:
        for source in row["sources"]:
            sources.setdefault((source["kind"], source["id"]), source)
    facts = [{"fact_id": s["id"], "source_id": s.get("source_id")} for (k, _), s in sources.items() if k == "patient_fact"]
    candidates = [SimpleNamespace(exercise_id=s["id"], registry_version=s.get("version"),
                                  registry_content_sha256=s.get("content_sha256"))
                  for (k, _), s in sources.items() if k == "registry_exercise"]
    evidence = [SimpleNamespace(pmid=s["id"], source=s.get("source"), permission_receipt=s.get("permission_receipt") or ())
                for (k, _), s in sources.items() if k == "evidence"]
    return build_coverage(
        claims=recorded["claims"], verdicts=recorded["verdicts"], candidates=candidates, evidence=evidence,
        assessment={"facts": facts}, withheld_paths=recorded["withheld_paths"], language=recorded["language"],
        delivered_paths={r["claim_path"]: r["delivered_path"] for r in recorded["recommendations"]},
        intake_needs=recorded["intake_requirements"],
    )


def test_recorded_domains_closed_without_evidence_are_the_doctors_decision():
    closed_without_evidence = []
    for job in JOBS:
        coverage = _replay(job)
        rows = {r["requirement_id"]: r for r in coverage["recommendations"]}
        recorded = {n["query_id"]: n for n in FIXTURE[job]["intake_requirements"]}
        for need in coverage["intake_requirements"]:
            linked = [rows[i] for i in need["recommendation_ids"] if not rows[i]["withheld"]]
            cites = any(s["kind"] == "evidence" for r in linked if r["state"] == "SUPPORTED" for s in r["sources"])
            before = recorded[need["query_id"]]
            if before["state"] == "SUPPORTED" and not before["doctor_decision_required"] and linked and not cites:
                closed_without_evidence.append((job, need["safety_domain"]))
                assert need.get("evidence_cited") is False, (job, need["safety_domain"])
                assert need["state"] == "CLINICAL_EVIDENCE_GAP" and need["doctor_decision_required"] is True
            if cites:
                assert need.get("evidence_cited") is True
    # the recording holds the defect: stroke red flags and ARDS monitoring / stop criteria among them
    assert ("bdd24020", "red_flags_escalation") in closed_without_evidence, closed_without_evidence


def test_a_domain_closes_on_a_verified_claim_citing_its_evidence():
    need = {"query_id": "safety:red_flags", "declared_state": "SUPPORTED", "external_search": True,
            "required": True, "reason": "r", "safety_domain": "red_flags_escalation", "origin_ids": []}
    claim = {"claim_path": "safety_alerts.0", "text": "alert", "server_leaf": True}

    def coverage(source_ids):
        verdict = {"claim_path": "safety_alerts.0", "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
                   "source_ids": source_ids, "associated_need_ids": ["safety:red_flags"], "reason_codes": []}
        return build_coverage(
            claims=[claim], verdicts=[verdict], candidates=[],
            evidence=[SimpleNamespace(pmid="12345678", source="pubmed", permission_receipt=())],
            assessment={"facts": [{"fact_id": "fact-01", "source_id": "case_history"}]},
            withheld_paths=[], language="en", delivered_paths={"safety_alerts.0": "safety_alerts.0"},
            intake_needs=[need],
        )["intake_requirements"][0]

    record_only = coverage(["fact-01"])
    assert record_only["state"] == "CLINICAL_EVIDENCE_GAP" and record_only["doctor_decision_required"]
    grounded = coverage(["fact-01", "12345678"])
    assert grounded["state"] == "SUPPORTED" and not grounded["doctor_decision_required"]
    # an ordinary (non-safety) need keeps closing on the record, as before
    ordinary = dict(need, safety_domain=None, external_search=False)
    verdict = {"claim_path": "safety_alerts.0", "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
               "source_ids": ["fact-01"], "associated_need_ids": ["safety:red_flags"], "reason_codes": []}
    row = build_coverage(
        claims=[claim], verdicts=[verdict], candidates=[], evidence=[],
        assessment={"facts": [{"fact_id": "fact-01", "source_id": "case_history"}]},
        withheld_paths=[], language="en", delivered_paths={"safety_alerts.0": "safety_alerts.0"},
        intake_needs=[ordinary],
    )["intake_requirements"][0]
    assert row["state"] == "SUPPORTED" and not row["doctor_decision_required"]
