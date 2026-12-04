"""A case longer than 15,000 characters reaches Calls 1-3 whole.

LEDGER HX H3 F3 / CG C-7. The plan author's case text was once cut at 15,000
characters (`prompt_sanitizer.py:165`, `max_length=15000`) with no marker. A
900-word case in long Uzbek or Russian words exceeds 15,000 characters, so the
cap would cut the end of a valid case. The sanitizer is absent from v2 and no
15,000 cap exists on the dispatch path (`git grep 15000` finds none); this
guard keeps it that way through the real pipeline: the case sent to Call 1
and the sources sent to Calls 2 and 3 are byte-identical to what was supplied.
"""

from __future__ import annotations

import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_three_stage_pipeline import _pipeline
from tests.bench.schema_double import SchemaDrivenProvider

WORD = "реабилитациялаштирилмаганликлари"  # one long word, no clinical content
CASE = " ".join(f"{WORD}{n}" for n in range(500)) + ". The end of the case is here."


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_every_call_receives_the_whole_case():
    assert len(CASE) > 15_000
    seen: dict[str, dict] = {}

    def capture(stage, hook):
        def wrapped(req, value):
            seen[stage] = json.loads(req.user_message or "{}")
            return hook(req, value)
        return wrapped

    hooks = {stage: capture(stage, hook) for stage, hook in candidate_hooks.HOOKS.items()}
    import asyncio

    asyncio.run(_pipeline(SchemaDrivenProvider(hooks=hooks)).run(
        case_text=CASE, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": CASE},
    ))
    assert seen["assess_patient_context"]["case"] == CASE
    assert seen["author_grounded_rehabilitation_plan"]["original_sources"]["case_history"] == CASE
    verify = json.dumps(seen["verify_complete_artifact"], ensure_ascii=False)
    assert "The end of the case is here." in verify
