"""DB-enforced invariant for invite consumption, reproduce-first.

InviteToken: used_at IS NOT NULL => status = 'ACCEPTED'. mark_used()/atomic_claim()
set status=ACCEPTED + used_at + patient_id together, but is_valid()/atomic_claim
gate a claim on status ALONE. A row with used_at set yet status still PENDING would
pass is_valid() and be re-claimed, linking a SECOND patient account to one invite.
The code maintains the two together; this makes the inconsistency impossible.

Run before the constraint exists and the "rejected" test FAILS (the invalid row
commits) — proving the DB accepted the inconsistency.
"""
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.models.invite_token import InviteToken, InviteStatus
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)


def _invite(**kw):
    base = dict(
        token="t" + str(kw.get("doctor_id", 1)).zfill(63),
        doctor_id=1,
        patient_name="P",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=72),
        status=InviteStatus.PENDING,
        used_at=None,
        patient_id=None,
    )
    base.update(kw)
    return InviteToken(**base)


def test_consumed_invite_left_pending_is_rejected():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    # used_at set but status still PENDING == the re-claimable row.
    db.add(_invite(status=InviteStatus.PENDING, used_at=datetime.now(timezone.utc), patient_id=5))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback(); db.close(); drop_all_sqlite_safe(engine, Base)


def test_pending_accepted_and_cancelled_invites_accepted():
    create_all_sqlite_safe(engine, Base)
    db = Session()
    # pending, unconsumed
    db.add(_invite(doctor_id=1, token="t".ljust(64, "1"), status=InviteStatus.PENDING, used_at=None))
    # accepted, consumed
    db.add(_invite(
        doctor_id=2, token="t".ljust(64, "2"),
        status=InviteStatus.ACCEPTED, used_at=datetime.now(timezone.utc), patient_id=5,
    ))
    # cancelled, never consumed (used_at NULL)
    db.add(_invite(doctor_id=3, token="t".ljust(64, "3"), status=InviteStatus.CANCELLED, used_at=None))
    db.commit()
    assert db.query(InviteToken).count() == 3
    db.close(); drop_all_sqlite_safe(engine, Base)
