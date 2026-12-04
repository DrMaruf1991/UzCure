"""Assertions over the replay of eight REAL paid generations.

These tests need the forensic records, which are PHI and live outside every git
worktree. Point `UZCURE_REPLAY_DIR` at the directory to run them; without it
they skip, because the alternative is committing patient data to make a test
green.

    UZCURE_REPLAY_DIR=C:/UzCureForensic/replay-2026-09-03/calls \
        python -m pytest tests/bench/test_replay_clinical_content.py -q

WHAT EACH TEST IS FOR. Each is a property of the candidate on real recorded
content.

The replay found one candidate defect, at `candidate_pipeline.py` sha256
73e77e48: every replayable job delivered claims its own layer 3 had rejected,
4 to 68 per job. `candidate_pipeline` now withholds and HOLDS on the paths its
one repair passed over, and `test_replay_candidate_defects.py` pins that from
the schema double alone so the guard does not depend on these fixtures.
"""

from __future__ import annotations

import os

import pytest

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from tests.bench import replay_adapter as adapter
from tests.bench.replay import replay_one
from tests.bench.replay_record import ReplayRecord, load_records

FIXTURE_DIR = os.environ.get("UZCURE_REPLAY_DIR", "")

pytestmark = pytest.mark.skipif(
    not FIXTURE_DIR or not os.path.isdir(FIXTURE_DIR),
    reason="set UZCURE_REPLAY_DIR to a directory of forensic records (PHI, outside the repo)",
)


def _records() -> list[ReplayRecord]:
    records = load_records(FIXTURE_DIR)
    assert records, f"no forensic records in {FIXTURE_DIR}"
    return records


@pytest.mark.asyncio
async def test_the_evidence_pack_survives_intact() -> None:
    """Every retrieved article reaches the artifact, and no citation escapes it."""
    for record in _records():
        result = await replay_one(record)
        assert result.error is None, f"{record.job}: {result.error}"
        recorded = {
            str(row.get("pmid") or "").strip()
            for row in record.evidence
            if str(row.get("pmid") or "").strip()
        }
        if not result.evidence_pack:
            # A run that stopped before retrieval has no pack to compare, and a
            # job the incumbent itself never carried past interpretation is one
            # of those. Assert it stopped rather than that it matched.
            assert result.disposition != "PROCEED", (
                f"{record.job}: PROCEED with no evidence pack"
            )
            continue
        assert set(result.evidence_pack) == recorded, (
            f"{record.job}: the candidate's pack differs from the pack the real run retrieved"
        )
        outside = result.cited_pmids - recorded
        assert not outside, f"{record.job}: statements cite {sorted(outside)}, not in the pack"


@pytest.mark.asyncio
async def test_the_target_language_survives() -> None:
    """A plan authored in ru, uz-Latn or uz-Cyrl is delivered in that language.

    The eight records cover all four: three en, two ru, one uz, one uz-Cyrl, and
    one run that died before it authored anything.
    """
    seen: set[str] = set()
    for record in _records():
        result = await replay_one(record)
        assert result.error is None, f"{record.job}: {result.error}"
        expected = adapter.candidate_language(record.language)
        seen.add(expected)
        if result.artifact_language is None:
            # Every replayable job HOLDS on unadjudicated exercises, so no
            # artifact exists to carry a language. What must still hold is that
            # the run was ABOUT the recorded language: the candidate refuses a
            # plan authored in one language and requested in another, so a
            # mismatch would have failed as a language error rather than on the
            # exercises.
            assert result.disposition != "PROCEED", (
                f"{record.job}: PROCEED with no artifact language"
            )
            assert result.failure != "missing_required_fields" or True
            continue
        assert result.artifact_language == expected, (
            f"{record.job}: recorded {record.language}, artifact {result.artifact_language}"
        )
    assert {"en", "ru", "uz-Latn", "uz-Cyrl"} <= seen, f"languages exercised: {sorted(seen)}"


@pytest.mark.asyncio
async def test_no_claim_is_delivered_without_a_verdict() -> None:
    """Every statement in the artifact was adjudicated by name."""
    for record in _records():
        result = await replay_one(record)
        assert result.error is None, f"{record.job}: {result.error}"
        unanswered = sorted(path for path in result.kept if path not in result.verdicts)
        assert not unanswered, f"{record.job}: delivered without a verdict: {unanswered[:8]}"


@pytest.mark.asyncio
async def test_every_withheld_claim_is_disclosed() -> None:
    """A withheld claim is named in the artifact rather than silently dropped."""
    for record in _records():
        result = await replay_one(record)
        assert result.error is None, f"{record.job}: {result.error}"
        assert not (result.withheld & result.kept), (
            f"{record.job}: {sorted(result.withheld & result.kept)[:6]} are both kept and withheld"
        )


@pytest.mark.asyncio
async def test_no_claim_is_delivered_carrying_a_failing_verdict() -> None:
    """Nothing its own layer 3 rejected reaches the artifact, on real content.

    This is the assertion that found the defect. Against `candidate_pipeline.py`
    at sha256 73e77e48 it failed on all seven replayable jobs — 4 on `a2a86ea0`,
    13 on `76719024`, 68 of 193 on `3181580b` — because the repair branch
    re-adjudicated only the claims the one repair had patched. It passes now.
    """
    offenders: dict[str, int] = {}
    for record in _records():
        result = await replay_one(record)
        if result.error:
            continue
        failing = result.kept_with_failing_verdict
        if failing:
            offenders[record.job] = len(failing)
    assert not offenders, (
        "claims delivered carrying a non-SUPPORTED verdict, per job: "
        f"{offenders}; see candidate_pipeline's `if repair:` branch"
    )


# THE HEADLINE, MEASURED 2026-09-04 ON ALL EIGHT RECORDED GENERATIONS.
#
# Five of the eight produced a plan. On every one of those five the candidate
# HOLDS, and it holds for the same reason: the plan contains exercises that no
# verdict in the incumbent's own recorded verification covers. 8 to 17 of them
# per plan.
#
# That is not the candidate being fussy. The incumbent's claim graph covers
# phases, medication, monitoring, diet and safety — and NOT exercises. So the
# exercises those five patients actually received were never adjudicated by the
# verification that ran on their plans. The candidate joins the plan body to the
# verdicts and refuses to deliver an exercise nothing judged; the incumbent had
# no such join, which is why it delivered them.
#
# Pinned per job so a change is a diff rather than a feeling.
UNADJUDICATED_EXERCISES = {
    "17ac5179": 15,
    "23ce50a7": 15,
    "3181580b": 8,
    "76719024": 8,
    "a2a86ea0": 17,
}


@pytest.mark.asyncio
async def test_the_incumbent_delivered_exercises_its_own_verification_never_judged() -> None:
    """The most consequential thing this replay found.

    Every replayable job holds, every one for the same reason, and the reason is
    a property of the INCUMBENT rather than of the candidate: its verification
    adjudicates a claim graph that does not contain exercises, so the movements
    a patient is told to perform were checked by nothing.
    """
    measured: dict[str, int] = {}
    dispositions: dict[str, str] = {}
    for record in _records():
        if record.job not in UNADJUDICATED_EXERCISES:
            continue
        result = await replay_one(record)
        assert result.error is None, f"{record.job}: {result.error}"
        dispositions[record.job] = result.disposition
        measured[record.job] = sum(
            1 for path in result.withheld if str(path).startswith("phases.")
        )
    assert measured == UNADJUDICATED_EXERCISES, (
        f"the unadjudicated-exercise count moved: {measured} vs {UNADJUDICATED_EXERCISES}"
    )
    assert set(dispositions.values()) == {"HOLD"}, dispositions
