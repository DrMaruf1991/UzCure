"""One exercise without a reviewed name in the plan language never stops the job.

LEDGER HX F§4.1 / F§4.3 / CB§8 (handed over by the provider/evidence/
translations wave): an offered registry row with no stored translation in the
target language could be selected by the author, and every bind after it
(candidate_pipeline: after authoring, after repair, final) stopped the whole
job with REGISTRY_BINDING_MISSING. "Generate broadly, warn precisely": the row
is not offered, the plan is generated from the rows that can be bound, and the
doctor is told which rows were left out (REGISTRY_ROWS_UNTRANSLATED, four
languages). Fail closed on the item: the untranslated row never reaches the
plan, not even under another name.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from app.features.plan_generation.application.review_localization import finding_detail
from tests.bench import candidate_hooks, fixtures
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_an_untranslated_row_is_left_out_and_disclosed_not_fatal(monkeypatch):
    original = fixtures.bench_pool

    def pool(size):
        rows = original(size)
        rows[0] = dataclasses.replace(rows[0], display_name_en=None, canonical_name="")
        return rows

    monkeypatch.setattr(fixtures, "bench_pool", pool)
    untranslated = str(pool(24)[0].exercise_id)
    offered = {}

    def author(req, value):
        offered["ids"] = json.loads(req.user_message).get("registry_candidates")
        return candidate_hooks.author(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.failure is None, outcome.failure
    assert outcome.artifact is not None
    ids = {str(row.get("registry_id") or row.get("id")) for row in offered["ids"] or []}
    assert untranslated not in ids
    plan = json.dumps(outcome.artifact["plan"], ensure_ascii=False)
    assert untranslated not in plan
    found = [f for f in outcome.findings if f.get("kind") == "registry_rows_untranslated"]
    assert found and found[0]["paths"] == [untranslated]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(found[0], language)
