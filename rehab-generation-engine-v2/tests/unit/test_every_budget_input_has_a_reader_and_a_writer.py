"""C3-7 / OM-85: no budget input, stage budget or reasoning table that nothing uses.

What the audit found (C3), verified on HEAD 65b73a6 before this change:
  * `CaseSignal.fact_count` and `.domain_count` were counted from every
    assessment and read by nothing; a comment said the domain count was "kept in
    the signal and reported" - nothing reported it;
  * `CaseSignal.evidence_conflict_count` drove an "evidence_conflict" driver
    and was never assigned anywhere in app/, so the driver could not fire;
  * `_BASE["plan_evidence_queries"]` budgeted a stage no request carries;
  * `context_estimator.REASONING_SHARE_PRIOR` held twelve retired stage names
    "for legacy callers"; no request carries any of them.
(The contradicting prompt sentence, item h, was closed in e74a0c5 and is pinned
by tests/unit/test_call_one_asks_what_it_needs_and_caches_what_repeats.py.)

`long_case` / `very_long_case` are NOT dead: the case layer 1 reads is the
900-word history plus the clinician's submitted fields, recorded snapshot
sources and a reconciliation addendum (worker._candidate_case_text), so its
word count can exceed 1,000. `large_artifact` is live through
`claim_count` (candidate_pipeline, before verification).
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
from pathlib import Path

from app.features.plan_generation.application import candidate_budget, context_estimator
from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.llm_functions import LayerOperation, LLMFunction

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "app" / "features" / "plan_generation"
# The presentation stages (chunked translation and its check) are live too:
# dispatch_budget owns their names.
from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGES  # noqa: E402

LIVE_STAGES = ({f.value for f in LLMFunction} | {o.value for o in LayerOperation}
               | set(PRESENTATION_STAGES))


def _engine_sources() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in ENGINE.rglob("*.py"))


def test_every_case_signal_field_is_read_by_the_budget():
    readers = "\n".join(
        inspect.getsource(obj)
        for obj in (
            CaseSignal.complexity_drivers.fget,
            CaseSignal.complexity_class.fget,
            candidate_budget.hold_rather_than_spend,
            candidate_budget.budget_for,
        )
    )
    unread = [f.name for f in dataclasses.fields(CaseSignal) if f"self.{f.name}" not in readers and f"signal.{f.name}" not in readers]
    assert unread == [], f"CaseSignal fields no budget decision reads: {unread}"


def test_every_case_signal_field_is_written_by_the_engine():
    """A field with a reader but no writer is a driver that can never fire."""
    tree = ast.parse(_engine_sources())
    written: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            written.update(keyword.arg for keyword in node.keywords if keyword.arg)
    unwritten = [f.name for f in dataclasses.fields(CaseSignal) if f.name not in written]
    assert unwritten == [], f"CaseSignal fields nothing in the engine ever sets: {unwritten}"


def test_every_stage_budget_names_a_stage_a_request_carries():
    assert set(candidate_budget._BASE) <= LIVE_STAGES, set(candidate_budget._BASE) - LIVE_STAGES


def test_the_reasoning_share_names_only_live_stages():
    assert not hasattr(context_estimator, "REASONING_SHARE_PRIOR")
    tree = ast.parse(inspect.getsource(context_estimator.reasoning_share_for))
    named = {
        comparator.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "stage"
        for comparator in node.comparators
        if isinstance(comparator, ast.Constant) and isinstance(comparator.value, str)
    }
    assert named and named <= LIVE_STAGES, named - LIVE_STAGES
