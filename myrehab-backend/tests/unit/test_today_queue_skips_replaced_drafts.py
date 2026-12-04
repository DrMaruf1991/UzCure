"""M8: Today's approval queue lists only drafts that still answer the patient's question.

A draft whose episode a newer generation replaced cannot be approved
(EPISODE_NOT_CURRENT), yet Today listed it beside the newer draft. A newer episode
that produced nothing does not replace it (register C7-1); a legacy job without an
episode is unaffected.
"""

from __future__ import annotations

import pytest

from app.db.database import Base, engine
from app.services.doctor_today import build_doctor_today, doctor_today_counts
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from tests.unit.test_generation_notices_follow_the_job import (  # noqa: F401
    _CID,
    _DID,
    _PID,
    _episode,
    _seed,
    db,
)

DRAFT = {"result_json": {"phases": []}}


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


def queue(db):
    today = build_doctor_today(db, doctor_user_id=_DID, clinic_id=_CID, patient_ids=[_PID])
    return [item["id"] for item in today["blocks"]["plan_reviews"]]


def test_superseded_episode_draft_not_in_queue(db):
    _seed(db, "m8-old", "succeeded", episode_id=_episode(db, 1, "superseded"), **DRAFT)
    _seed(db, "m8-new", "succeeded", episode_id=_episode(db, 2, "open"), **DRAFT)

    assert queue(db) == ["m8-new"]


def test_superseded_by_empty_episode_stays(db):
    _seed(db, "m8-kept", "succeeded", episode_id=_episode(db, 1, "superseded"), **DRAFT)
    _seed(db, "m8-failed", "failed", episode_id=_episode(db, 2, "open"))

    assert queue(db) == ["m8-kept"]


def test_legacy_job_without_episode_stays(db):
    _seed(db, "m8-legacy", "succeeded", **DRAFT)

    assert queue(db) == ["m8-legacy"]


def test_counts_match_items(db):
    _seed(db, "m8-old", "succeeded", episode_id=_episode(db, 1, "superseded"), **DRAFT)
    _seed(db, "m8-new", "succeeded", episode_id=_episode(db, 2, "open"), **DRAFT)

    today = build_doctor_today(db, doctor_user_id=_DID, clinic_id=_CID, patient_ids=[_PID])
    counts = doctor_today_counts(db, doctor_user_id=_DID, clinic_id=_CID, patient_ids=[_PID])
    assert today["counts"]["plan_reviews"] == len(today["blocks"]["plan_reviews"]) == 1
    assert counts["plan_reviews"] == 1
