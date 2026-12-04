"""Every recorded staging generation, replayed offline through the v2 pipeline (no provider, DB or network).

Skips unless STAGING_REPLAY_CORPUS points at the protected export. The per-job table is written to
REPLAY_REPORT (when set) so before/after runs can be compared side by side.
"""
import json
import os

import pytest

from tests.replay.staging_corpus import BOUNDED_FOLLOWUPS, LOGICAL_STAGES, RecordExhausted, load_corpus, replay

JOBS = load_corpus()
pytestmark = pytest.mark.skipif(not JOBS, reason="protected staging replay corpus not supplied")
_ROWS: list[dict] = []


def _row(result):
    outcome = result.outcome
    return {
        "job": result.job.short,
        "language": result.job.target_language,
        "live_status": result.job.job.get("status"),
        "live_error": result.job.job.get("error_code"),
        "live_stages": result.job.stages,
        "live_wall_s": result.job.live_wall_s,
        "live_cost_usd": round(result.job.live_cost_usd, 4),
        "replay_stages": result.stages,
        "record_exhausted_at": result.exhausted,
        "replay_disposition": getattr(outcome, "disposition", None),
        "replay_artifact": bool(getattr(outcome, "artifact", None)),
        "replay_error": f"{type(result.error).__name__}: {result.error}" if result.error else None,
        "findings": [f.get("code") or f.get("kind") for f in (getattr(outcome, "findings", None) or [])
                     if isinstance(f, dict)][:12],
    }


@pytest.fixture(scope="module", autouse=True)
def _report():
    yield
    target = os.environ.get("REPLAY_REPORT")
    if target and _ROWS:
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(_ROWS, handle, ensure_ascii=False, indent=1)


@pytest.mark.parametrize("job", JOBS, ids=[j.short for j in JOBS])
def test_recorded_generation_replays_within_three_logical_calls(job):
    result = replay(job)
    _ROWS.append(_row(result))
    # Never a fourth logical call. A case that succeeded live is fully answered by its record, so the
    # pipeline must not ask for model work the live run never bought. A case that failed live may now
    # go further than the record reaches; that is reported (record_exhausted_at), not hidden.
    assert result.logical_calls <= 3, result.stage_counts
    if job.job.get("status") == "succeeded":
        assert not result.exhausted, result.exhausted
        assert not isinstance(result.error, RecordExhausted), result.error
        assert result.error is None, f"{type(result.error).__name__}: {result.error}"
    assert all(result.stage_counts[s] <= 1 for s in LOGICAL_STAGES + BOUNDED_FOLLOWUPS), result.stage_counts
    # Generate broadly: a case that produced a plan live must still produce one.
    if job.job.get("status") == "succeeded":
        assert getattr(result.outcome, "artifact", None), (result.outcome.disposition, _row(result)["findings"])
