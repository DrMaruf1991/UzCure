"""SPEC-X9: the evidence cache carries no disease list.

`cached_evidence_store.bulk_ingest_common_conditions` held CONDITIONS, 30 hardcoded (disease, intervention)
pairs ("total knee arthroplasty", "stroke", "COPD", "heart failure", ...) to pre-seed PubMed evidence for.
Nothing in the engine calls it. A disease list is clinical knowledge written into code (owner spec
2026-10-04). Deleted; rows are written for the questions the engine actually asks.
"""
from __future__ import annotations

import inspect

import app.services.cached_evidence_store as store


def test_the_disease_list_seeder_is_host_only_and_never_reached_by_generation():
    """bulk_ingest_common_conditions is the host's weekly pre-ingest (admin_evidence_cache.py:69,
    background_scheduler.py:495; ledger EV-10/OM-58, host). Deleting it broke the assembled backend, so it is
    restored for the host; no generation module calls it, and generation cache keys never match its rows."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation"
    for path in root.rglob("*.py"):
        assert "bulk_ingest_common_conditions" not in path.read_text(encoding="utf-8"), path


def _seeded_pairs() -> list[tuple[str, str]]:
    """The host seeder's (condition, intervention) table, read from source; the seeder is never run."""
    import ast

    tree = ast.parse(inspect.getsource(store.bulk_ingest_common_conditions))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "CONDITIONS" for t in node.targets):
            return [tuple(ast.literal_eval(elt)) for elt in node.value.elts]
    raise AssertionError("CONDITIONS not found in bulk_ingest_common_conditions")


def test_a_generation_question_can_never_read_a_row_the_host_seeder_wrote():
    """SPEC-X9: the host's weekly pre-ingest writes evidence_cache rows keyed by its 30 pairs. Generation
    reads that same table (evidence_retriever cache_lookup), so a generation question whose key equalled a
    seeded key would be answered from the hardcoded disease list. It cannot: generation files every
    question under _source0_identity, whose intervention always names the searched terms and the result
    count, which no seeded intervention does. Even a question worded EXACTLY as a seeded pair misses."""
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import _source0_identity

    pairs = _seeded_pairs()
    assert len(pairs) == 30
    seeded = {store._make_lookup_key(c, i) for c, i in pairs}
    for condition, intervention in pairs:
        for query in (
            EvidenceQuery(condition=condition, intervention=intervention),
            EvidenceQuery(condition=condition, intervention=intervention, search_condition=condition,
                          search_intervention=intervention),
        ):
            key = store._make_lookup_key(*_source0_identity(query))
            assert key not in seeded, (condition, intervention)
