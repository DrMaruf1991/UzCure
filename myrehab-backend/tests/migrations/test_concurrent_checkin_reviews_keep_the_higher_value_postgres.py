"""Two concurrent check-ins never lose the higher pain value of a review (RC-029 residual).

The clinical-rules hand-back left "concurrent-writer overwrite in raise_review"
open. `record_review` is the one writer of a (day record, code) review: it reads
the row FOR UPDATE, inserts under uq_daily_log_reviews_log_code and only ever
RAISES trigger_pain_score. This proves on the migrated PostgreSQL schema, with
two real connections, that the second writer waits for the first and then
neither overwrites a higher value nor creates a second row, in both orders and
for both the existing-row and the first-insert race. Fixture rows are committed
(two connections must see them) and removed in `finally`.
"""

from __future__ import annotations

import os
import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL schema",
)
CODE = "CONCURRENCY_FIXTURE"


@pytest.fixture
def day_record():
    from app.models.clinic import Clinic
    from app.models.daily_log import DailyLog
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    created_clinic_one = False
    with Session(engine) as db:
        tag = uuid4().hex[:8]
        clinic = Clinic(name="Concurrent review clinic", slug=f"conc-review-{tag}", city="Tashkent", is_active=True)
        db.add(clinic)
        db.flush()
        if db.get(Clinic, 1) is None:  # v106 daily_logs.clinic_id DEFAULT 1 drift (RC-033), see sibling tests
            db.add(Clinic(id=1, name="Fixture clinic 1", slug=f"fixture-clinic-1-{tag}", city="Tashkent", is_active=True))
            created_clinic_one = True
            db.flush()
        user = User(role="patient", is_active=True)
        db.add(user)
        db.flush()
        patient = Patient(clinic_id=clinic.id, user_id=user.id, enrollment_status="active")
        db.add(patient)
        db.flush()
        log = DailyLog(patient_id=patient.id, pain_score=5)
        db.add(log)
        db.commit()
        ids = {"clinic": clinic.id, "user": user.id, "patient": patient.id, "log": log.id}
    try:
        yield engine, ids
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM daily_log_reviews WHERE daily_log_id = :l"), {"l": ids["log"]})
            c.execute(text("DELETE FROM daily_logs WHERE id = :l"), {"l": ids["log"]})
            c.execute(text("DELETE FROM patients WHERE id = :p"), {"p": ids["patient"]})
            c.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids["user"]})
            c.execute(text("DELETE FROM clinics WHERE id = :c"), {"c": ids["clinic"]})
            if created_clinic_one:
                c.execute(text("DELETE FROM clinics WHERE id = 1"))
        engine.dispose()


def _race(engine, log_id, first_pain, second_pain, *, seed=None):
    """First writer records and holds its transaction; the second runs meanwhile."""
    from app.models.daily_log import DailyLog
    from app.services.checkin_review import record_review

    if seed is not None:
        with Session(engine) as db:
            record_review(db, db.get(DailyLog, log_id), review_code=CODE, trigger_pain_score=seed)
            db.commit()
    first = Session(engine)
    record_review(first, first.get(DailyLog, log_id), review_code=CODE, trigger_pain_score=first_pain)
    outcome = {}

    def second_writer():
        with Session(engine) as db:
            try:
                _, new = record_review(db, db.get(DailyLog, log_id), review_code=CODE, trigger_pain_score=second_pain)
                db.commit()
                outcome["new_information"] = new
            except Exception as exc:  # recorded and asserted below, never swallowed
                outcome["error"] = repr(exc)

    thread = threading.Thread(target=second_writer)
    thread.start()
    time.sleep(1.5)
    waited = thread.is_alive()  # the second writer must be blocked behind the first
    first.commit()
    first.close()
    thread.join(timeout=30)
    assert not thread.is_alive(), "the second writer never finished"
    with engine.connect() as c:
        rows = c.execute(text("SELECT trigger_pain_score FROM daily_log_reviews "
                              "WHERE daily_log_id = :l AND review_code = :c"), {"l": log_id, "c": CODE}).all()
    return waited, outcome, [r[0] for r in rows]


@pytest.mark.parametrize("seed", [None, 6], ids=["first-insert race", "existing-row race"])
def test_a_lower_concurrent_value_never_overwrites_a_higher_one(day_record, seed):
    engine, ids = day_record
    waited, outcome, values = _race(engine, ids["log"], first_pain=9, second_pain=7, seed=seed)
    assert "error" not in outcome, outcome
    assert waited, "the second writer did not wait for the first: no serialisation"
    assert values == [9], f"exactly one review keeping the higher value, got {values}"
    assert outcome["new_information"] is False, "a lower value is not new information"


@pytest.mark.parametrize("seed", [None, 6], ids=["first-insert race", "existing-row race"])
def test_a_higher_concurrent_value_raises_the_review_once(day_record, seed):
    engine, ids = day_record
    waited, outcome, values = _race(engine, ids["log"], first_pain=7, second_pain=9, seed=seed)
    assert "error" not in outcome, outcome
    assert waited
    assert values == [9], f"exactly one review raised to the higher value, got {values}"
    assert outcome["new_information"] is True
