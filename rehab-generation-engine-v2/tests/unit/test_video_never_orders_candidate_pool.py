"""Regression: media availability must not decide the candidate pool.

`SqlExerciseRepo.pool_for()` used to order by `video_status.desc()` as the
FIRST key, then truncate to PLAN_V2_EXERCISE_POOL_LIMIT (default 50). Measured
against the LIVE registry on 2026-09-01, specialty 'cardiac', 328 active rows:

    top-50 under that ordering  : verified 50  (100%)
    top-50 by clinical ranking  : verified 39, unavailable 6, placeholder 5
    clinically-ranked exercises displaced purely by video status: 11 of 50

145 of 328 clinically active cardiac exercises were therefore unreachable for
selection because nobody had filmed them. The sort was lexical over a
String(20), so the effective rank was

    verified > unavailable > placeholder > not_required

which put the class that DELIBERATELY needs no demonstration (education,
breathing, pacing, ADL) dead last — below a dead placeholder URL — making those
the first exercises truncated out of the pool.

This asserts on the ORDER BY the repo actually issues. A DB is not used: the
registry model carries a Postgres ARRAY column that SQLite cannot create, and
mocking the ordering away would defeat the point, so the query builder itself
is recorded.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo


class _RecordingQuery:
    """Chainable Query double that records every order_by() it is given."""

    def __init__(self, recorder: list) -> None:
        self._recorder = recorder

    def order_by(self, *clauses):
        self._recorder.append(clauses)
        return self

    def all(self):
        return []

    def __getattr__(self, _name):
        # filter / limit / options / distinct / join ... all stay chainable.
        return lambda *a, **k: self


class _RecordingSession:
    def __init__(self) -> None:
        self.order_by_clauses: list = []

    def query(self, *_a, **_k):
        return _RecordingQuery(self.order_by_clauses)

    def rollback(self) -> None:
        # Each registry read ends its transaction (review F2).
        pass


def _ordering_columns() -> list[str]:
    session = _RecordingSession()
    repo = SqlExerciseRepo(session)
    asyncio.run(
        repo.pool_for(
            specialties=["cardiac"],
            body_regions=["chest"],
            condition_keywords=["cardiac rehabilitation"],
            limit=50,
        )
    )
    assert session.order_by_clauses, "pool_for() issued no ORDER BY at all"
    names: list[str] = []
    for clauses in session.order_by_clauses:
        for clause in clauses:
            names.append(str(clause))
    return names


def test_video_status_never_orders_the_candidate_pool():
    rendered = _ordering_columns()
    offending = [c for c in rendered if "video" in c.lower()]
    assert not offending, (
        "candidate selection is ordered by media availability: "
        f"{offending}. Video answers 'how do I perform it?', never 'is this "
        "appropriate for this patient?'. Clinical appropriateness must be "
        "determined independently of video availability."
    )


def test_candidate_pool_is_ordered_by_clinical_rank():
    rendered = " | ".join(_ordering_columns()).lower()
    assert "quality_score" in rendered, "clinical quality must rank the pool"
    assert "difficulty_rank" in rendered, "difficulty must rank the pool"
