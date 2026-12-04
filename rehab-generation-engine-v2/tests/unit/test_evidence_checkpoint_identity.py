"""An evidence checkpoint is found again after EvidenceQuery grows a field at its default.

Measured 2026-10-05: 5cb5baa added `publication_scope` and `safety_domain` to EvidenceQuery. The checkpoint
key was `snapshot_key("evidence", asdict(query))`, so every query's key changed, including default ones;
every checkpoint taken before it was unreachable. The replay of the two recorded failed staging jobs
(aa715cc2, df81cf0a) fell through to the live source (tests/bench/test_staging_failed_job_replay.py), and a
resumed job would have searched again instead of reusing its stored evidence. 5cb5baa's own rule ("a
default request keeps its exact-cache identity") was applied to the PubMed cache key, not to this one.
"""
import dataclasses
import hashlib
import json

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT,
    evidence_checkpoint_key,
)

# The key's field set as checkpoints were written before 5cb5baa. A new EvidenceQuery field must be added
# either here (it changes every key: a deliberate re-key) or to EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT.
KEYED_FIELDS = (
    "condition", "domain", "icd10_code", "max_results", "drugs", "query_id", "intervention", "population",
    "rehabilitation_phase", "status", "reason", "origin_ids", "search_condition", "search_intervention",
)


def _pre_b2b_key(query: EvidenceQuery) -> str:
    payload = {name: getattr(query, name) for name in KEYED_FIELDS}
    payload = json.loads(json.dumps(payload))  # tuples as lists, as asdict + json.dumps wrote them
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "evidence:" + hashlib.sha256(raw.encode()).hexdigest()


QUERY = EvidenceQuery(condition="post-stroke spasticity", query_id="q1", intervention="stretching",
                      population="adults", drugs=("baclofen",), origin_ids=("f1",))


def test_a_default_query_keeps_the_key_it_had_before_the_new_fields():
    assert evidence_checkpoint_key(QUERY) == _pre_b2b_key(QUERY)


@pytest.mark.parametrize("change", [{"publication_scope": "all_publication_types"},
                                    {"safety_domain": "interactions"}])
def test_a_non_default_new_field_is_its_own_search(change):
    """A lifted scope or a label domain returns other articles: it may not reuse the default's evidence."""
    assert evidence_checkpoint_key(dataclasses.replace(QUERY, **change)) != evidence_checkpoint_key(QUERY)


def test_every_query_field_is_keyed_or_omitted_at_its_default():
    names = {f.name for f in dataclasses.fields(EvidenceQuery)}
    assert names == set(KEYED_FIELDS) | set(EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT), (
        "a new EvidenceQuery field changes every evidence checkpoint key; key it (KEYED_FIELDS, a deliberate "
        "re-key) or omit it at its default (EVIDENCE_IDENTITY_OMITTED_AT_DEFAULT)")
