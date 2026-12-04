"""A generation must be able to say where its time and money went (RC-46).

REPRODUCED, and the reason an external audit had to reconstruct claim-grounding
cost from scattered container logs instead of querying it:

  * `generation_stage` is a field of LLMRequest (ports.py:212 class, field at
    :244) and is set at 8+ call sites -- clinical_interpretation,
    claim_verification, claim_evidence_query, registry_targeting, ...
  * LLMResponse has NO such field.
  * `SpendTrackingLLMProvider.call_with_tool` (spend_ledger.py:54) holds BOTH
    objects and calls `record(response)` -- discarding the request.
  * `record()` therefore reads only the response, so the stage is gone before
    any accounting happens.
  * `totals()` aggregates one flat bucket; `job_repo.record_usage` persists
    that onto the job row (worker.py:723) on every terminal path.

So the value is produced correctly and dropped three steps downstream, and the
job row can say what a generation cost IN TOTAL but never which stage spent it.
Nothing can be optimised that cannot first be measured, and every "62% of
generation time" claim about this pipeline is unverifiable until it can.

The fix is at the single accounting boundary the wrapper's own docstring
describes, so a stage added later cannot silently opt out of attribution.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.features.plan_generation.application import spend_ledger


def _resp(**kw):
    base = dict(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=0,
        estimated_cost_usd=0.01,
        latency_ms=1000,
        model="claude-opus-5",
    )
    base.update(kw)
    return SimpleNamespace(**base)


# ── the accounting boundary must carry the stage ─────────────────────────────


def test_record_attributes_a_call_to_its_stage() -> None:
    spend_ledger.begin()
    spend_ledger.record(_resp(), generation_stage="claim_verification")
    entry = spend_ledger.totals()["call_entries"][0]
    assert entry["generation_stage"] == "claim_verification"


def test_the_wrapper_passes_the_stage_from_the_request() -> None:
    """The one line that lost it: `record(response)` with `request` in scope."""

    class Inner:
        async def call_with_tool(self, request):
            return _resp()

    spend_ledger.begin()
    wrapper = spend_ledger.SpendTrackingLLMProvider(Inner())
    request = SimpleNamespace(generation_stage="claim_evidence_query")
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        wrapper.call_with_tool(request)
    )
    assert spend_ledger.totals()["call_entries"][0]["generation_stage"] == ("claim_evidence_query")


# ── the breakdown operators actually need ────────────────────────────────────


def test_totals_break_down_by_stage() -> None:
    spend_ledger.begin()
    spend_ledger.record(
        _resp(latency_ms=90000, estimated_cost_usd=0.21, input_tokens=30953, output_tokens=12500),
        generation_stage="claim_verification",
    )
    spend_ledger.record(
        _resp(latency_ms=5594, estimated_cost_usd=0.0206, input_tokens=7663, output_tokens=440),
        generation_stage="claim_evidence_query",
    )
    spend_ledger.record(
        _resp(latency_ms=1000, estimated_cost_usd=0.01),
        generation_stage="claim_verification",
    )

    by_stage = spend_ledger.totals()["by_stage"]
    assert set(by_stage) == {"claim_verification", "claim_evidence_query"}

    verify = by_stage["claim_verification"]
    assert verify["calls"] == 2
    assert verify["latency_ms"] == 91000
    assert verify["input_tokens"] == 31053
    assert round(verify["estimated_cost_usd"], 6) == 0.22

    query = by_stage["claim_evidence_query"]
    assert query["calls"] == 1
    assert query["latency_ms"] == 5594


def test_the_breakdown_reconciles_with_the_flat_total() -> None:
    """A breakdown that does not sum to the total is worse than none: it would
    send someone optimising a stage that is not where the money went."""
    spend_ledger.begin()
    for stage in ("clinical_interpretation", "claim_verification", "registry_targeting"):
        spend_ledger.record(_resp(), generation_stage=stage)
        spend_ledger.record(_resp(), generation_stage=stage)

    t = spend_ledger.totals()
    by = t["by_stage"]
    assert sum(s["calls"] for s in by.values()) == len(t["call_entries"])
    assert sum(s["input_tokens"] for s in by.values()) == t["input_tokens"]
    assert sum(s["output_tokens"] for s in by.values()) == t["output_tokens"]
    assert sum(s["latency_ms"] for s in by.values()) == t["latency_ms"]
    assert round(sum(s["estimated_cost_usd"] for s in by.values()), 6) == round(
        t["estimated_cost_usd"], 6
    )


# ── it must never become a new way for a job to fail ─────────────────────────


def test_a_call_with_no_stage_is_attributed_not_dropped() -> None:
    """An unattributed call must still be counted, under a named bucket.

    Dropping it would make the breakdown disagree with the total, which is the
    defect this test file exists to prevent.
    """
    spend_ledger.begin()
    spend_ledger.record(_resp())
    by = spend_ledger.totals()["by_stage"]
    assert list(by) == ["unattributed"]
    assert by["unattributed"]["calls"] == 1


def test_accounting_never_raises_on_a_bad_stage() -> None:
    """Telemetry must not be able to fail a clinical generation."""
    spend_ledger.begin()
    spend_ledger.record(_resp(), generation_stage=object())  # not a string
    spend_ledger.record(_resp(), generation_stage=None)
    assert len(spend_ledger.totals()["call_entries"]) == 2


def test_no_ledger_open_is_still_safe() -> None:
    spend_ledger._CALLS.set(None)
    spend_ledger.record(_resp(), generation_stage="claim_verification")  # must not raise


# ── recurrence guards: the ways this could silently come back ────────────────


def test_accounting_still_has_exactly_one_boundary() -> None:
    """A call path that bypasses the wrapper loses BOTH spend and stage.

    The wrapper's docstring calls itself "the single accounting boundary". This
    keeps that literally true: if a second `record(` caller appears, attribution
    is no longer guaranteed for every call, and the audit-by-log-archaeology
    problem returns for whatever that path does.
    """
    import pathlib
    import re

    callers = []
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    for path in (repo_root / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if re.search(r"(?<!def )\brecord\(", line) and "spend" in text[:2000].lower():
                callers.append(f"{path.relative_to(repo_root).as_posix()}:{n}")
    # Assert the invariant, not a line number: coupling to a line makes this
    # fail on any edit above it and teaches people to update the expectation
    # rather than read it.
    assert len(callers) == 1, "spend accounting must have exactly ONE call site, found: " + str(
        callers
    )
    assert callers[0].startswith("app/features/plan_generation/application/spend_ledger.py:"), (
        callers
    )


def test_every_declared_stage_is_a_usable_label() -> None:
    """A stage passed as empty/None would silently land in `unattributed`.

    That still reconciles, so nothing breaks -- but the operator loses the very
    attribution this exists for, and it would go unnoticed. Catch it here.
    """
    import pathlib
    import re

    bad = []
    for path in pathlib.Path("app").rglob("*.py"):
        for n, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            m = re.search(r'generation_stage\s*=\s*("([^"]*)"|None)', line)
            if m and (m.group(1) == "None" or not (m.group(2) or "").strip()):
                bad.append(f"{path.as_posix()}:{n}")
    assert bad == [], "empty/None generation_stage at: " + str(bad)


def test_the_breakdown_survives_the_persistence_boundary() -> None:
    """`by_stage` must be JSON-serialisable, because worker.py:723 hands the
    whole totals dict to job_repo.record_usage for the job row."""
    import json

    spend_ledger.begin()
    spend_ledger.record(_resp(), generation_stage="claim_verification")
    round_tripped = json.loads(json.dumps(spend_ledger.totals()))
    assert round_tripped["by_stage"]["claim_verification"]["calls"] == 1


def test_every_link_from_ledger_to_api_carries_the_breakdown() -> None:
    """The drop-at-a-boundary class, which bit TWICE in this one fix.

    First the request->response boundary lost `generation_stage`; then, with
    that fixed, `record_usage` still wrote only four scalar columns and lost
    `by_stage` -- proven live by job 9507164c, whose row carried totals with no
    attribution. A breakdown that is computed and then dropped one layer down is
    indistinguishable, from the operator's seat, from never computing it.

    Each link is asserted separately so a future edit that removes any ONE of
    them fails here rather than silently restoring the write-only state.
    """
    import inspect

    from app.features.plan_generation.api import routes, schemas
    from app.features.plan_generation.application.ports import JobRecord
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_job import PlanGenerationJob

    # 1. the ledger computes it
    assert "by_stage" in inspect.getsource(spend_ledger.totals)
    # 2. a column exists to hold it, and it is NOT encrypted (must stay queryable)
    assert "stage_usage_json" in PlanGenerationJob.__table__.columns
    assert "JSON" in str(PlanGenerationJob.__table__.columns["stage_usage_json"].type).upper()
    # 3. record_usage writes it — MERGED across attempts since 2026-09-03, so a
    #    requeued job's row carries both attempts' stages rather than only the
    #    retry's (the same defect this test names, one column over).
    repo_src = inspect.getsource(job_repo)
    from app.features.plan_generation.infrastructure.usage_reconciliation import apply_job_usage_summary
    assert "apply_job_usage_summary(row, calls, current=totals)" in inspect.getsource(job_repo.SqlJobRepo.record_usage)
    summary_src = inspect.getsource(apply_job_usage_summary)
    assert 'row.stage_usage_json = reconciled.get("by_stage")' in summary_src
    assert "reconcile_durable_usage(" in summary_src
    # 4. the row->DTO mapper reads it back
    assert "stage_usage=(row.stage_usage_json or None)" in repo_src
    # 5. the DTO carries it
    assert "stage_usage" in JobRecord.__dataclass_fields__
    # 6. the API schema declares it
    assert "stage_usage" in schemas.JobStatusResponse.model_fields
    # 7. the route actually passes it: calls and latency per stage. Its tokens and
    #    dollars are operator data and stay in the row (review I2).
    assert "stage_usage = stage_usage_for_read(" in inspect.getsource(routes)
    assert "stage_usage=_operator_free(stage_usage)" in inspect.getsource(routes)
