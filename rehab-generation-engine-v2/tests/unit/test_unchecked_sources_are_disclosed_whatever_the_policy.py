"""A source not checked against current PubMed is disclosed whatever the policy says,
and an unchecked registry PMID is never offered to the author.

LEDGER EV-1 / C5-9 / OM-48 / OM-49 remainder (handed over by the provider/
evidence/translations wave, whose retriever now stamps `pubmed_current` only on
sources whose current PubMed publication types were read):

* candidate_pipeline disclosed `evidence_retraction_status_limited` only when
  the policy bundle said `unknown_status: "disclose"`; the staging bundle
  carries `{}`, so no doctor was ever told that a source went unchecked.
* pipeline/sources.py sent each registry row's `evidence_pmids` to Call 2:
  never checked against PubMed and not citable (membership is the pack).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle
from tests.bench import candidate_hooks, fixtures
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _limited(outcome):
    return [f for f in outcome.findings if f.get("kind") == "evidence_retraction_status_limited"]


def test_an_unchecked_source_is_disclosed_under_a_policy_that_does_not_ask(monkeypatch):
    outcome, _ = run(candidate_hooks.HOOKS)
    assert outcome.artifact is not None
    found = _limited(outcome)
    assert found, "bench sources carry retraction_status 'unknown' and must be disclosed"
    assert found[0]["paths"]


def test_sources_checked_against_current_pubmed_raise_nothing(monkeypatch):
    original = fixtures.BenchEvidence.retrieve

    async def checked(self, query):
        return [dataclasses.replace(a, retraction_status="pubmed_current") for a in await original(self, query)]

    monkeypatch.setattr(fixtures.BenchEvidence, "retrieve", checked)
    outcome, _ = run(candidate_hooks.HOOKS)
    assert outcome.artifact is not None
    assert not _limited(outcome)


def test_registry_pmids_are_not_offered_to_the_author(monkeypatch):
    original = fixtures.bench_pool

    def pool(size):
        return [dataclasses.replace(row, evidence_pmids=["12345678"]) for row in original(size)]

    monkeypatch.setattr(fixtures, "bench_pool", pool)
    seen = {}

    def author(req, value):
        seen["rows"] = json.loads(req.user_message).get("registry_candidates") or []
        return candidate_hooks.author(req, value)

    run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert seen["rows"]
    assert all("evidence_pmids" not in row for row in seen["rows"])
